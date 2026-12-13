"""Atlas query-targeting alert, follow-up of 12 Dec 2026: the remaining scans found after #160 was deployed
(once a minute the pipeline status counted every upload; every 6 h the photo clean-up read every review item and
every order; the Market brand tabs read every live offer)."""
from app.models.order import Order
from app.models.pipeline import PipelineItem, PipelineUpload


def _declared(model):
    out = {}
    for ix in model.Settings.indexes:
        if hasattr(ix, "document"):
            out[ix.document.get("name") or str(list(ix.document["key"].items()))] = ix.document
        else:
            keys = [(ix, 1)] if isinstance(ix, str) else ix
            out[str(keys)] = {"key": dict(keys)}
    return out


def _keys(model):
    return [list(d["key"].items()) for d in _declared(model).values()]


def test_processed_last_hour_has_an_index():
    assert [("processed_at", -1)] in _keys(PipelineUpload)


def test_brand_tabs_are_covered_by_status_brand():
    assert [("status", 1), ("brand", 1)] in _keys(Order)


def test_photo_lookups_have_partial_indexes():
    item = _declared(PipelineItem)["image_id_str"]
    assert item["partialFilterExpression"] == {"image_id": {"$type": "string"}}
    order = _declared(Order)["source_image_str"]
    assert order["partialFilterExpression"] == {"source_image": {"$type": "string"}}


def test_photo_queries_state_the_partial_filter():
    # a partial index is only used when the query implies its filter expression
    import inspect
    from app.services import pipeline
    src = inspect.getsource(pipeline._delete_unused_images)
    assert '{"image_id": {"$in": chunk, "$type": "string"}}' in src
    assert '{"source_image": {"$in": urls, "$type": "string"}}' in src
