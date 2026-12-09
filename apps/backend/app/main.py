from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
import logging
import json
from beanie import PydanticObjectId

from app.core.config import settings
from app.api.v1.router import api_router
from app.db.session import connect_to_mongo, close_mongo_connection
from app.services.websocket import manager
from app.core.security import decode_access_token
from app.models.user import User
from app.models.chat import Conversation, Message, ConversationType

# Import Socket.IO manager
from app.services.socketio_manager import socket_app, sio as socketio_server, manager as socketio_manager

# Import unified broadcast service
from app.services.broadcast import broadcast_service

# uvicorn configures its own loggers but leaves the root logger without a
# handler, so anything an application module logs below WARNING is dropped.
# That is how a failed verification email left no trace at all: the diagnostics
# were print() to a container's block-buffered stdout, and the levels that did
# survive had nowhere to go. Log to stderr, which is not block-buffered.
logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)

# Outbound mail carries the one-time codes for signup and passwordless login,
# and a misconfiguration there is invisible from the outside: the provider refuses
# the message, the API still answers 200, and the user waits for a code that was
# never sent. Say so at boot rather than one failed signup at a time.
if settings.ENVIRONMENT != "development":
    if not (settings.MAILGUN_API_KEY and settings.MAILGUN_DOMAIN) and not settings.POSTMARK_API_KEY:
        logger.error(
            "No email provider is configured (MAILGUN_API_KEY + MAILGUN_DOMAIN, or "
            "POSTMARK_API_KEY) — signup and passwordless login cannot deliver "
            "their one-time codes"
        )
    elif bool(settings.MAILGUN_API_KEY) != bool(settings.MAILGUN_DOMAIN):
        logger.error(
            "Only one of MAILGUN_API_KEY and MAILGUN_DOMAIN is set — Mailgun is "
            "not used until both are"
        )
    if not settings.EMAIL_FROM:
        logger.error(
            "EMAIL_FROM is not set — outbound mail has no sender address and "
            "the email provider will refuse it"
        )

# Create FastAPI app
fastapi_app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="WatchSphere - Premium Watch Trading Platform",
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS Middleware
# In development, allow all origins. In production, use settings.cors_origins
# Note: allow_origins=["*"] + allow_credentials=True is invalid per CORS spec,
# so in debug mode we use allow_origin_regex to match any origin instead.
if settings.DEBUG:
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )
else:
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

# GZip Middleware for response compression
fastapi_app.add_middleware(GZipMiddleware, minimum_size=1000)

# Include API router
fastapi_app.include_router(api_router, prefix=settings.API_V1_PREFIX)

# Initialize the unified broadcast service with both managers
broadcast_service.set_ws_manager(manager)
broadcast_service.set_socketio_server(socketio_server)
broadcast_service.set_socketio_manager(socketio_manager)


@fastapi_app.get("/")
async def root():
    """Root endpoint - health check"""
    return {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "running",
        "docs": "/docs",
    }


@fastapi_app.get("/health")
async def health_check():
    """Health check endpoint for monitoring"""
    return {"status": "healthy"}


@fastapi_app.get("/debug/connections")
async def debug_connections():
    """Debug endpoint to check current WebSocket/Socket.IO connections"""
    from app.services.socketio_manager import manager as socketio_manager

    ws_users = list(manager.active_connections.keys())
    ws_conversation_members = {k: list(v) for k, v in manager.conversation_members.items()}

    sio_users = list(socketio_manager.user_to_sids.keys())
    sio_sids = {k: list(v) for k, v in socketio_manager.user_to_sids.items()}

    return {
        "websocket": {
            "connected_users": ws_users,
            "conversation_members": ws_conversation_members,
        },
        "socketio": {
            "connected_users": sio_users,
            "user_sids": sio_sids,
        }
    }


# ============== Native WebSocket Endpoint (for web clients) ==============

@fastapi_app.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str = Query(...)
):
    """
    WebSocket endpoint for real-time chat functionality.
    Connect with: ws://host/ws?token=<jwt_token>
    """
    logger.info(f"Native WebSocket: Connection attempt received")
    user_id = None
    user_name = None
    user_avatar = None

    try:
        # Verify token
        payload = decode_access_token(token)
        if not payload or "sub" not in payload:
            logger.warning(f"Native WebSocket: Invalid token")
            await websocket.close(code=4001, reason="Invalid token")
            return

        user_id = payload["sub"]
        logger.info(f"Native WebSocket: Token valid for user {user_id}")

        user = await User.get(PydanticObjectId(user_id))
        if not user:
            logger.warning(f"Native WebSocket: User {user_id} not found")
            await websocket.close(code=4001, reason="User not found")
            return

        user_name = user.name
        user_avatar = user.profile_image_thumbnail_url or user.profile_image_url

        # Connect the user
        await manager.connect(websocket, user_id, user_name)
        logger.info(f"Native WebSocket: User {user_id} ({user_name}) connected successfully")

        # Send connection confirmation (wrapped in try-except for race conditions)
        try:
            await websocket.send_json({
                "type": "connection",
                "data": {"status": "connected", "user_id": user_id}
            })
        except Exception as e:
            logger.warning(f"Native WebSocket: Failed to send connection confirmation to {user_id}: {e}")
            # Client may have disconnected immediately, continue anyway

        # Handle incoming messages
        while True:
            data = await websocket.receive_json()
            await handle_websocket_message(websocket, user_id, user_name, user_avatar, data)

    except WebSocketDisconnect:
        logger.info(f"Native WebSocket: User {user_id} disconnected")
    except Exception as e:
        logger.error(f"Native WebSocket: Error for user {user_id}: {e}", exc_info=True)
    finally:
        if user_id:
            manager.disconnect(websocket, user_id)
            # Broadcast offline status
            await manager.broadcast_presence(user_id, online=False)


async def handle_websocket_message(
    websocket: WebSocket,
    user_id: str,
    user_name: str,
    user_avatar: str,
    data: dict
):
    """Handle incoming WebSocket messages."""
    message_type = data.get("type")
    payload = data.get("data", {})

    if message_type == "conversation:join":
        # Join a conversation room - support both camelCase and snake_case
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        if conversation_id:
            manager.join_conversation(user_id, conversation_id)
            await websocket.send_json({
                "type": "conversation:joined",
                "data": {"conversationId": conversation_id}
            })

    elif message_type == "conversation:leave":
        # Leave a conversation room
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        if conversation_id:
            manager.leave_conversation(user_id, conversation_id)

    elif message_type == "typing:start":
        # User started typing
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        if conversation_id:
            await manager.send_typing_indicator(
                conversation_id, user_id, user_name, is_typing=True
            )

    elif message_type == "typing:stop":
        # User stopped typing
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        if conversation_id:
            await manager.send_typing_indicator(
                conversation_id, user_id, user_name, is_typing=False
            )

    elif message_type == "message:send":
        # Send a new message
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        content = payload.get("content")
        temp_id = payload.get("tempId") or payload.get("temp_id")
        reply_to = payload.get("replyTo") or payload.get("reply_to")

        if conversation_id and content:
            try:
                # Get conversation to verify access
                conversation = await Conversation.get(PydanticObjectId(conversation_id))
                if not conversation or user_id not in conversation.participant_ids:
                    await websocket.send_json({
                        "type": "error",
                        "data": {"message": "Conversation not found or access denied"}
                    })
                    return

                # Create and save message
                logger.info(f"WebSocket message_send: Creating message with conversation_id={conversation_id} (type: {type(conversation_id)})")
                message = Message(
                    conversation_id=conversation_id,
                    sender_id=user_id,
                    content=content,
                    reply_to_id=reply_to,
                )
                await message.insert()
                logger.info(f"WebSocket message_send: Saved message with id={message.id}, conversation_id={message.conversation_id}")

                # Update conversation timestamp
                conversation.updated_at = message.created_at
                await conversation.save()

                # Prepare message data - using camelCase consistently for all platforms
                message_data = {
                    "id": str(message.id),
                    "conversationId": conversation_id,
                    "senderId": user_id,
                    "senderName": user_name,
                    "senderAvatar": user_avatar,
                    "content": content,
                    "type": "text",
                    "status": "sent",
                    "timestamp": message.created_at.isoformat(),
                    "replyTo": reply_to,
                    "tempId": temp_id,
                }

                # Use unified broadcast service to send to BOTH WebSocket and Socket.IO clients
                await broadcast_service.broadcast_message(
                    conversation_id, message_data, user_id,
                    participant_ids=conversation.participant_ids
                )

                # Broadcast unread count update to other participants
                for participant_id in conversation.participant_ids:
                    if participant_id != user_id:
                        # Get updated unread count for this participant
                        unread_count = await Message.find(
                            Message.conversation_id == conversation_id,
                            Message.sender_id != participant_id,
                            Message.read == False,
                        ).count()
                        await broadcast_service.broadcast_unread_update(
                            participant_id, conversation_id, unread_count
                        )

            except Exception as e:
                logger.error(f"Error sending message: {e}")
                await websocket.send_json({
                    "type": "message:failed",
                    "data": {"tempId": temp_id, "error": str(e)}
                })

    elif message_type == "messages:read":
        # Mark messages as read - support both camelCase and snake_case
        conversation_id = payload.get("conversationId") or payload.get("conversation_id")
        message_ids = payload.get("messageIds") or payload.get("message_ids", [])

        if conversation_id and message_ids:
            await manager.broadcast_message_read(
                conversation_id, message_ids, user_id
            )

    elif message_type == "ping":
        # Keep-alive ping
        await websocket.send_json({"type": "pong"})


# ============== Combined ASGI Application ==============
# Mount Socket.IO for mobile clients using socket.io-client
# The FastAPI app handles REST API and native WebSocket for web clients

# Create combined ASGI app that routes /socket.io to Socket.IO and everything else to FastAPI
from starlette.routing import Mount
from starlette.applications import Starlette

# The main 'app' that uvicorn will run
# Socket.IO will be available at /socket.io/ path
# FastAPI handles everything else including /ws for native WebSocket
async def startup():
    await connect_to_mongo()
    from app.core.config import settings as _settings
    role = (_settings.PROCESS_ROLE or "all").strip().lower()
    logger.info("Startup: process role %s", role)
    if role != "worker":
        # API: fill the market caches now instead of on the first visitor's request.
        try:
            import asyncio as _asyncio
            from app.services.market_warmup import warm_market_caches
            _asyncio.create_task(warm_market_caches())
        except Exception as e:
            logger.warning(f"Startup: market warm-up not scheduled: {e}")
    if role == "api":
        # Every background job (pipeline, expiry, audits, cleanups) runs in the worker service.
        return
    await _start_background_jobs()


async def _start_background_jobs():
    # First and on its own: deletes only, so it also runs while Atlas blocks writes
    # over quota, and the space it frees is what lets the other writes succeed.
    try:
        from app.services.wtb_wts_service import cleanup_stale_run_rows
        removed = await cleanup_stale_run_rows()
        logger.info("Startup: deleted %d stale generator row file(s)", removed)
    except Exception as e:
        logger.warning(f"Startup: stale generator row files not deleted: {e}")
    # Clean up any expired GridFS files from previous runs
    try:
        from app.api.v1.endpoints.wtb_wts import _cleanup_all_expired
        await _cleanup_all_expired()
        from app.api.v1.endpoints.whatsapp import cleanup_expired_whatsapp_files
        await cleanup_expired_whatsapp_files()
        logger.info("Startup: cleaned up expired files")
    except Exception as e:
        logger.warning(f"Startup: failed to clean up expired files: {e}")
    # Central FX table: refresh when older than a day (the daily cron calls
    # POST /api/v1/fx/refresh; this covers restarts and a missed run).
    try:
        import asyncio as _asyncio
        from app.services.fx import refresh_if_stale
        _asyncio.create_task(refresh_if_stale())
    except Exception as e:
        logger.warning(f"Startup: FX refresh not scheduled: {e}")
    # Generator pipeline: requeue uploads a stopped instance left "processing"
    # and start the worker for anything still waiting.
    try:
        import asyncio as _asyncio
        from app.services import pipeline_multi
        from app.services.pipeline import queue_poll_loop, recover_interrupted_uploads
        if pipeline_multi.enabled():
            # PIPELINE_PROCESSES > 1: this process supervises; child processes drain the queue.
            await pipeline_multi.ensure_indexes()
        _asyncio.create_task(recover_interrupted_uploads())
        # Uploads queued by the API-only process (PROCESS_ROLE=api) are picked up from MongoDB.
        _asyncio.create_task(queue_poll_loop())
    except Exception as e:
        logger.warning(f"Startup: pipeline recovery not scheduled: {e}")
    # Pipeline files out of MongoDB (Firebase Storage) and a cleanup every few hours, so the
    # 5 GB database never fills up and pauses processing again.
    try:
        import asyncio as _asyncio
        from app.services.pipeline import storage_loop
        _asyncio.create_task(storage_loop())
    except Exception as e:
        logger.warning(f"Startup: pipeline storage loop not scheduled: {e}")
    # Market stats of the codes the pipeline touched: one recompute every minute for all workers.
    try:
        import asyncio as _asyncio
        from app.services.market_stats import stats_flush_loop
        _asyncio.create_task(stats_flush_loop())
    except Exception as e:
        logger.warning(f"Startup: market stats flush not scheduled: {e}")
    # Imported offers expire 10 (WTS) / 14 (WTB) days after the dealer's last
    # post: hourly sweep, first run now.
    try:
        import asyncio as _asyncio
        from app.services.offer_lifecycle import expiry_loop
        _asyncio.create_task(expiry_loop())
    except Exception as e:
        logger.warning(f"Startup: offer expiry not scheduled: {e}")
    # Email the admins when exports arrive but no order is created for two hours.
    try:
        import asyncio as _asyncio
        from app.services.pipeline_alert import stall_alert_loop
        _asyncio.create_task(stall_alert_loop())
    except Exception as e:
        logger.warning(f"Startup: pipeline stall alert not scheduled: {e}")
    # Daily audit of the imported offers against their own dealer lines (06:00 UTC, once a day).
    try:
        import asyncio as _asyncio
        from app.services.parser_audit import parser_audit_loop
        _asyncio.create_task(parser_audit_loop())
    except Exception as e:
        logger.warning(f"Startup: parser audit not scheduled: {e}")
    # Daily clean-up of duplicate live offers (OFFER_COLLAPSE_MODE: off by default, dry_run, apply).
    try:
        import asyncio as _asyncio
        from app.services.offer_dedupe import collapse_loop
        _asyncio.create_task(collapse_loop())
    except Exception as e:
        logger.warning(f"Startup: offer clean-up not scheduled: {e}")
    # Card thumbnails for watches saved with only a full-size image (the Market grid loaded
    # 1600 px photos into 236 px cards).
    try:
        import asyncio as _asyncio
        from app.services.thumbnails import thumbnail_loop
        _asyncio.create_task(thumbnail_loop())
    except Exception as e:
        logger.warning(f"Startup: thumbnail backfill not scheduled: {e}")

async def _flush_market_stats():
    from app.services.market_stats import shutdown_flush
    await shutdown_flush()


async def _stop_pipeline_children():
    from app.services import pipeline_multi
    await pipeline_multi.shutdown()


app = Starlette(
    routes=[
        Mount('/socket.io', app=socket_app),
        Mount('/', app=fastapi_app),
    ],
    on_startup=[startup],
    on_shutdown=[_stop_pipeline_children, _flush_market_stats, close_mongo_connection],
)

# Add CORS middleware to the outer Starlette app so preflight OPTIONS requests
# are handled before routing to FastAPI or Socket.IO sub-apps
if settings.DEBUG:
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )
