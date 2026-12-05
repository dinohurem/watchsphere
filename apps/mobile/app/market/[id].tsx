import { View, Text, StyleSheet, ScrollView, TouchableOpacity, Modal, TextInput, KeyboardAvoidingView, Platform, GestureResponderEvent, Linking, Alert, Dimensions, Animated, Easing, InteractionManager, ActivityIndicator } from 'react-native';
import { SheetModal } from '@/components/SheetModal';
import { AppImage as Image } from '@/components/AppImage';
import { LoadingAnimation } from '@/components/LoadingAnimation';
import { SafeAreaView } from 'react-native-safe-area-context';
import { router, useLocalSearchParams, useFocusEffect } from 'expo-router';
import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import Svg, { Path, Circle, Line, Rect, G, Defs, LinearGradient as SvgLinearGradient, Stop } from 'react-native-svg';
import { LinearGradient } from 'expo-linear-gradient';
import { api } from '@/services/api';
import { useAuthStore } from '@watchsphere/shared/stores';
import { useFilters, OrderBookFilterState } from '@/contexts/FilterContext';
import { wp, hp, sp, fp, SCREEN_WIDTH } from '@/utils/responsive';
import { LogoIcon } from '@/components/LogoIcon';
import { GuideTarget, useGuide } from '@/contexts/GuideContext';
import { useV2 } from '@/contexts/V2Context';
import { GUIDE_MOCK_WATCH_DETAILS, GUIDE_MOCK_BUY_ORDERS, GUIDE_MOCK_SELL_ORDERS } from '@/data/guideMockData';
import { useCurrency } from '@/contexts/CurrencyContext';
import { useTrackRecentlyViewed } from '@/hooks/useTrackRecentlyViewed';
import {
  AGE_TONE_COLORS,
  ageTone,
  convertAmount,
  flagEmoji,
  formatAge,
  formatApprox,
  formatCount,
  formatPrice,
  signedRemark,
} from '@/utils/marketFormat';
import {
  ChipMenu,
  CurrencyPickerSheet,
  RetailChip,
  ToolbarChip,
  TrendChip,
  useChipMenu,
} from '@/components/detail/DetailChips';
import { ChatBubbleIcon, DetailBellIcon, DetailStarIcon } from '@/components/detail/DetailIcons';
import {
  DEFAULT_TABLE_PERIOD,
  PriceTrend,
  RetailComparison,
  SortMode,
  TABLE_PERIODS,
  TABLE_PERIOD_DAYS,
  TablePeriod,
  periodLabel,
  toTrendPeriod,
} from '@/components/detail/detailTypes';
import { CountUpText, PopIcon, useReduceMotion } from '@/components/detail/motion';
import { Shimmer, SkeletonCrossFade } from '@/components/market/Shimmer';
import { StaggerIn } from '@/components/market/StaggerIn';
import { PriceTrendSheet } from '@/components/detail/PriceTrendSheet';
import { RetailPricesSheet } from '@/components/detail/RetailPricesSheet';
import { AlertsSheet, AlertsSheetStart } from '@/components/alerts/AlertsSheet';
import { WatchAlert, fetchAlertsForWatch } from '@/components/alerts/alertModel';
import { buildWhatsAppOrderMessage, buildWhatsAppUrl } from '@watchsphere/shared/utils/whatsappMessage';

// Country flag as emoji; flagEmoji maps the server code "UK" to the ISO code GB.

function CountryFlag({ countryCode, size = 14 }: { countryCode: string; size?: number }) {
  return (
    <Text style={{ fontSize: size, lineHeight: size * 1.3 }}>
      {flagEmoji(countryCode)}
    </Text>
  );
}

// Back Arrow Icon
function BackArrow() {
  return (
    <Svg width={24} height={24} viewBox="0 0 24 24" fill="none">
      <Path
        d="M15 18L9 12L15 6"
        stroke="#1D1D1F"
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Trend Up Icon (matches Figma exactly)
function TrendUpIcon({ color = '#4AA078' }: { color?: string }) {
  return (
    <Svg width={17} height={17} viewBox="0 0 17 17" fill="none">
      <Path
        d="M1.5 11.5L5.5 7.5L8 10L14.5 3.5"
        stroke={color}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M10 3.5H14.5V8"
        stroke={color}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Trend Down Icon
function TrendDownIcon({ color = '#D35741' }: { color?: string }) {
  return (
    <Svg width={17} height={17} viewBox="0 0 17 17" fill="none">
      <Path
        d="M1.5 5.5L5.5 9.5L8 7L14.5 13.5"
        stroke={color}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M10 13.5H14.5V9"
        stroke={color}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Order Book Icon (exact Figma SVG - 24px_bag-bookmark 2)
function OrderBookIcon({ color = "#1D1D1F" }: { color?: string }) {
  return (
    <Svg width={22} height={22} viewBox="0 0 22 22" fill="none">
      {/* Bag handles */}
      <Path
        d="M8.25 8.25008V3.66675C8.25 2.14797 9.48117 0.916748 11 0.916748C12.5188 0.916748 13.75 2.14797 13.75 3.66675V8.25008"
        stroke={color}
        strokeWidth={1.83333}
        strokeLinecap="square"
      />
      {/* Bag body */}
      <Path
        d="M17.4167 8.25024V5.50024H11H4.58335V11.0002L3.18857 17.9741C2.96167 19.1084 3.82938 20.1669 4.9863 20.1669H9.16667"
        stroke={color}
        strokeWidth={1.83333}
        strokeMiterlimit={10}
        strokeLinecap="square"
      />
      {/* Bookmark ribbon */}
      <Path
        d="M19.2502 11.9167H13.7502C13.2439 11.9167 12.8335 12.3271 12.8335 12.8334V20.1667L16.5002 17.4167L20.1668 20.1667V12.8334C20.1668 12.3271 19.7564 11.9167 19.2502 11.9167Z"
        stroke={color}
        strokeWidth={1.83333}
        strokeMiterlimit={10}
        strokeLinecap="square"
      />
    </Svg>
  );
}

// Filter Icon (exact Figma SVG - 24px_bars-filter 2)
function FilterIcon() {
  return (
    <Svg width={22} height={22} viewBox="0 0 22 22" fill="none">
      {/* Middle bar */}
      <Path d="M5.5 10.9998H16.5" stroke="#1D1D1F" strokeWidth={1.83333} strokeMiterlimit={10} strokeLinecap="square" />
      {/* Top bar (longest) */}
      <Path d="M1.8335 4.58325H20.1668" stroke="#1D1D1F" strokeWidth={1.83333} strokeMiterlimit={10} strokeLinecap="square" />
      {/* Bottom bar (shortest) */}
      <Path d="M9.16699 17.4167H12.8337" stroke="#1D1D1F" strokeWidth={1.83333} strokeMiterlimit={10} strokeLinecap="square" />
    </Svg>
  );
}

// Star Icon (exact Figma SVG - 24px_star-2 1)
function StarIcon({ filled = false }: { filled?: boolean }) {
  return (
    <Svg width={22} height={22} viewBox="0 0 22 22" fill="none">
      {/* 5-pointed star outline */}
      <Path
        d="M11.0002 2.05811L13.786 7.70294L20.0166 8.60769L15.5084 13.0031L16.5726 19.208L11.0002 16.2793L5.4278 19.208L6.49205 13.0031L1.98389 8.60769L8.21447 7.70294L11.0002 2.05811Z"
        stroke="#1D1D1F"
        fill={filled ? "#1D1D1F" : "none"}
        strokeWidth={1.83333}
        strokeMiterlimit={10}
        strokeLinecap="square"
      />
    </Svg>
  );
}

// Social Search Icon - Globe with magnifier (matches home quick access)
function SocialSearchIcon() {
  return (
    <Svg width={22} height={22} viewBox="0 0 16 16" fill="none">
      {/* Globe circle */}
      <Path d="M6.5 12C9.53757 12 12 9.53757 12 6.5C12 3.46243 9.53757 1 6.5 1C3.46243 1 1 3.46243 1 6.5C1 9.53757 3.46243 12 6.5 12Z" stroke="#1D1D1F" strokeWidth={1.2} strokeLinecap="round" strokeLinejoin="round" />
      {/* Globe horizontal line */}
      <Path d="M1 6.5H12" stroke="#1D1D1F" strokeWidth={1.2} strokeLinecap="round" strokeLinejoin="round" />
      {/* Globe vertical arc */}
      <Path d="M6.5 1C7.93261 2.55556 8.75 4.47826 8.75 6.5C8.75 8.52174 7.93261 10.4444 6.5 12C5.06739 10.4444 4.25 8.52174 4.25 6.5C4.25 4.47826 5.06739 2.55556 6.5 1Z" stroke="#1D1D1F" strokeWidth={1.2} strokeLinecap="round" strokeLinejoin="round" />
      {/* Magnifier handle */}
      <Path d="M10.5 10.5L15 15" stroke="#1D1D1F" strokeWidth={1.2}
        strokeLinecap="round"
      />
    </Svg>
  );
}

// Arrow Right Icon
function ArrowRightIcon() {
  return (
    <Svg width={18} height={18} viewBox="0 0 18 18" fill="none">
      <Path
        d="M4 9H14M14 9L10 5M14 9L10 13"
        stroke="#212121"
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Close Icon (X)
function CloseIcon({ color = "#212121" }: { color?: string }) {
  return (
    <Svg width={18} height={18} viewBox="0 0 18 18" fill="none">
      <Path
        d="M4 4L14 14M14 4L4 14"
        stroke={color}
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Check Icon for success state
function CheckIcon({ size = 32, color = "#4A90D9" }: { size?: number; color?: string }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" fill="none">
      <Path
        d="M5 13L9 17L19 7"
        stroke={color}
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

// Sparkle Icon for AI (exact Figma SVG - 18px_sparkle-2 1, purple filled)
function SparkleIcon() {
  return (
    <Svg width={21} height={21} viewBox="0 0 21 21" fill="none">
      {/* Main sparkle - 4 pointed star */}
      <Path
        d="M19.2786 7.06176L15.4519 5.54859L13.9375 1.72075C13.6727 1.05341 12.5749 1.05341 12.31 1.72075L10.7957 5.54859L6.96902 7.06176C6.63535 7.19359 6.41485 7.51676 6.41485 7.87493C6.41485 8.2331 6.63418 8.55627 6.96902 8.6881L10.7957 10.2013L12.31 14.0291C12.4419 14.3628 12.765 14.5821 13.1232 14.5821C13.4814 14.5821 13.8045 14.3628 13.9364 14.0291L15.4507 10.2013L19.2774 8.6881C19.6111 8.55627 19.8316 8.2331 19.8316 7.87493C19.8316 7.51676 19.6134 7.19359 19.2786 7.06176Z"
        fill="#8450DB"
      />
      {/* Small sparkle bottom left */}
      <Path
        fillRule="evenodd"
        clipRule="evenodd"
        d="M5.54126 11.0836C5.94276 11.0836 6.29275 11.3569 6.39014 11.7464L6.96281 14.0371L9.25348 14.6098C9.64301 14.7072 9.91627 15.0571 9.91627 15.4586C9.91627 15.8602 9.64301 16.2101 9.25348 16.3075L6.96281 16.8802L6.39014 19.1709C6.29275 19.5604 5.94276 19.8337 5.54126 19.8337C5.13975 19.8337 4.78976 19.5604 4.69237 19.1709L4.1197 16.8802L1.82903 16.3075C1.4395 16.2101 1.16624 15.8602 1.16624 15.4586C1.16624 15.0571 1.4395 14.7072 1.82903 14.6098L4.1197 14.0371L4.69237 11.7464C4.78976 11.3569 5.13975 11.0836 5.54126 11.0836Z"
        fill="#8450DB"
      />
    </Svg>
  );
}

// Empty chart state component
function ChartEmptyState({ width, height }: { width: number; height: number }) {
  return (
    <View style={{ width, height, justifyContent: 'center', alignItems: 'center' }}>
      <View style={{
        backgroundColor: '#F5F5F5',
        borderRadius: sp(12),
        paddingHorizontal: wp(20),
        paddingVertical: hp(16),
        alignItems: 'center',
      }}>
        <Text style={{
          fontFamily: 'HankenGrotesk_500Medium',
          fontSize: fp(14),
          color: '#8E8E93',
          textAlign: 'center',
        }}>
          Not enough data to display price trends
        </Text>
      </View>
    </View>
  );
}

// Price Chart Component with interactive touch
interface PriceChartProps {
  data: number[];
  width: number;
  height: number;
  selectedIndex: number | null;
  onSelectIndex: (index: number | null) => void;
}

function PriceChart({ data, width, height, selectedIndex, onSelectIndex }: PriceChartProps) {
  // Show empty state if no data or insufficient data points
  if (!data || data.length < 2) {
    return <ChartEmptyState width={width} height={height} />;
  }

  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const padding = sp(20);
  const chartWidth = width - padding * 2;
  const chartHeight = height - padding * 2;

  // Calculate point coordinates for interaction
  const getPointAtIndex = (index: number) => {
    const x = padding + (index / (data.length - 1)) * chartWidth;
    const y = padding + chartHeight - ((data[index] - min) / range) * chartHeight;
    return { x, y };
  };

  // Handle touch to find closest point
  const handleTouch = (event: GestureResponderEvent) => {
    const { locationX } = event.nativeEvent;

    // Find the closest data point based on X coordinate
    const relativeX = locationX - padding;
    const indexFloat = (relativeX / chartWidth) * (data.length - 1);
    const closestIndex = Math.max(0, Math.min(data.length - 1, Math.round(indexFloat)));

    onSelectIndex(closestIndex);
  };

  // Create path for the line
  const pathData = data.map((value, index) => {
    const x = padding + (index / (data.length - 1)) * chartWidth;
    const y = padding + chartHeight - ((value - min) / range) * chartHeight;
    return `${index === 0 ? 'M' : 'L'} ${x} ${y}`;
  }).join(' ');

  // Create area fill path
  const areaPath = `${pathData} L ${padding + chartWidth} ${padding + chartHeight} L ${padding} ${padding + chartHeight} Z`;

  // Grid lines
  const gridLines = [0.25, 0.5, 0.75].map((pct) => padding + chartHeight * (1 - pct));

  // Get selected point position
  const selectedPoint = selectedIndex !== null ? getPointAtIndex(selectedIndex) : null;

  return (
    <View
      onStartShouldSetResponder={() => true}
      onMoveShouldSetResponder={() => true}
      onResponderGrant={handleTouch}
      onResponderMove={handleTouch}
    >
      <Svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
        <Defs>
          <SvgLinearGradient id="areaGradient" x1="0" y1="0" x2="0" y2="1">
            <Stop offset="0%" stopColor="#4AA078" stopOpacity={0.2} />
            <Stop offset="100%" stopColor="#4AA078" stopOpacity={0} />
          </SvgLinearGradient>
        </Defs>

        {/* Grid lines */}
        {gridLines.map((y, i) => (
          <Line
            key={i}
            x1={padding}
            y1={y}
            x2={width - padding}
            y2={y}
            stroke="rgba(0,0,0,0.05)"
            strokeWidth={1}
            strokeDasharray="4,4"
          />
        ))}

        {/* Area fill */}
        <Path d={areaPath} fill="url(#areaGradient)" />

        {/* Line */}
        <Path d={pathData} stroke="#212121" strokeWidth={2} fill="none" />

        {/* Selected point indicator */}
        {selectedPoint && (
          <>
            {/* Vertical dashed line */}
            <Line
              x1={selectedPoint.x}
              y1={padding}
              x2={selectedPoint.x}
              y2={padding + chartHeight}
              stroke="rgba(33, 33, 33, 0.3)"
              strokeWidth={1}
              strokeDasharray="4,4"
            />
            {/* Selected point dot */}
            <Circle
              cx={selectedPoint.x}
              cy={selectedPoint.y}
              r={6}
              fill="#FFFFFF"
              stroke="#212121"
              strokeWidth={2}
            />
          </>
        )}

        {/* Current price dot (only show if no selection or selection is the last point) */}
        {(selectedIndex === null || selectedIndex === data.length - 1) && (
          <Circle
            cx={padding + chartWidth}
            cy={padding + chartHeight - ((data[data.length - 1] - min) / range) * chartHeight}
            r={4}
            fill="#212121"
          />
        )}
      </Svg>
    </View>
  );
}

// Time period selector
const TIME_PERIODS = ['1d', '7d', '1m', '3m', '1y'];

// Remarks arrive from the parser joined by more than one delimiter: keyword
// remarks are comma-joined ("only watch, USDT"), location remarks are appended
// after a semicolon, and an import price flag is appended after a pipe. A
// location remark carries its own commas ("Need in HK, US, AE"), so it is kept
// whole instead of being split on them.
const LOCATION_REMARK_RE = /^(?:watch|need)\s+in\b/i;

function splitRemarks(raw: string): string[] {
  return raw
    .split(/\s*[;|]\s*/)
    .flatMap((part) => (LOCATION_REMARK_RE.test(part.trim()) ? [part] : part.split(/\s*,\s*/)))
    .map((part) => signedRemark(part.trim()))
    .filter(Boolean);
}

interface WatchDetails {
  id: string;
  brand: string;
  model: string;
  reference: string;
  ws_code?: string;
  image?: string;
  imageThumbnail?: string;
  currency: string;
  marketPriceMin: number;
  marketPriceMax: number;
  priceChange: number;
  bestBid: number;
  bestAsk: number;
  spread: number;
  priceHistory: number[];
  wtsCount?: number;
  wtbCount?: number;
}

// Default empty watch state
const DEFAULT_WATCH: WatchDetails = {
  id: '',
  brand: '',
  model: '',
  reference: '',
  image: undefined,
  currency: 'EUR',
  marketPriceMin: 0,
  marketPriceMax: 0,
  priceChange: 0,
  bestBid: 0,
  bestAsk: 0,
  spread: 0,
  priceHistory: [],
};

interface OrderBookItem {
  id: string;
  country_code: string;
  country_name?: string;
  date: string;
  // Buy requests may state no condition (empty) and no target price (null).
  condition: string;
  price: number | null;
  currency?: string;
  // Buy requests only: the buyer already has a customer ("sold order").
  firm_order?: boolean;
  has_box?: boolean;
  has_papers?: boolean;
  user_id?: string;
  user_name?: string;
  whatsapp_phone?: string;
  ws_code?: string | null;
  year?: number | null;
  year_raw?: string | null;
  remarks?: string;
  created_at?: string;
  usd_price?: number | null;
  // No longer counted for the lowest price / median; listed while the period includes it.
  expired?: boolean;
}

type BookSide = 'wts' | 'wtb';
/** Opening sort per side: WTS shows the cheapest offers, WTB the newest requests. */
const DEFAULT_SORT_BY_SIDE: Record<BookSide, SortMode> = { wts: 'cheapest', wtb: 'newest' };

/** Paging state of one side of the order book (GET /orders/book-page). */
interface BookPageMeta {
  /** Rows after every filter: the length of the whole list. */
  total: number;
  hasMore: boolean;
  /** Rows on this side before the location / year / period filters. */
  sideTotal: number;
  /** Position of the first loaded row: > 0 when opened at a highlighted listing further down. */
  start: number;
}

const EMPTY_BOOK_META: BookPageMeta = { total: 0, hasMore: false, sideTotal: 0, start: 0 };
// Opened at a highlighted listing: rows shown above it; the rest above load on demand.
const HIGHLIGHT_CONTEXT = 3;

/** MM/YY for display; bare years and ranges stay as they are. */
function formatBookDate(dateStr: string | undefined): string {
  if (!dateStr) return '-';
  // Bare 4-digit year (e.g., "2022") – show as-is (no month fabrication)
  if (/^\d{4}\+?$/.test(dateStr)) return dateStr;
  // Year range ("2019-2021"): new Date() read it as a date and showed "05/87"
  if (/^\d{4}\s*[-–/]\s*\d{4}\+?$/.test(dateStr)) return dateStr.replace('-', '–');
  // MM.DD.YY format from backend
  const parts = dateStr.split('.');
  if (parts.length === 3) return `${parts[0]}/${parts[2]}`;
  const date = new Date(dateStr);
  if (isNaN(date.getTime())) return dateStr;
  const month = (date.getMonth() + 1).toString().padStart(2, '0');
  const year = date.getFullYear().toString().slice(-2);
  return `${month}/${year}`;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function toOrderBookItem(order: any): OrderBookItem {
  return {
    id: order.id,
    country_code: order.country_code || 'us',
    country_name: order.country_name,
    date: formatBookDate(order.date),
    condition: order.condition || '',
    price: order.price ?? null,
    currency: order.price != null ? order.currency || 'EUR' : undefined,
    firm_order: !!order.firm_order,
    has_box: order.has_box,
    has_papers: order.has_papers,
    user_id: order.user_id,
    user_name: order.user_name,
    whatsapp_phone: order.whatsapp_phone,
    remarks: order.remarks,
    created_at: order.created_at,
    usd_price: order.usd_price ?? null,
    expired: !!order.expired,
  };
}

export default function WatchDetailsScreen() {
  const {
    id: rawId,
    reference,
    brand,
    model,
    ws_code: wsCodeParam,
    fromUserWatchlist,
    highlight: highlightParam,
    side: sideParam,
  } = useLocalSearchParams<{
    id: string;
    reference?: string;
    brand?: string;
    model?: string;
    ws_code?: string;
    fromUserWatchlist?: string;
    /** Comma-separated order ids to highlight (push / Activity, spec N2 / M4). */
    highlight?: string;
    side?: 'wts' | 'wtb';
  }>();
  // Decode the ID to handle references with special characters (e.g., 5711/1A-010)
  const id = rawId ? decodeURIComponent(rawId) : rawId;
  const { t } = useTranslation();
  const { isAuthenticated, user } = useAuthStore();
  const { isGuideActive } = useGuide();
  const { v2Enabled } = useV2();
  const { getOrderBookFilterCount, hasActiveOrderBookFilters } = useFilters();
  const [watch, setWatch] = useState<WatchDetails>(DEFAULT_WATCH);
  const [loading, setLoading] = useState(true);
  const [buyOrders, setBuyOrders] = useState<OrderBookItem[]>([]);
  const [sellOrders, setSellOrders] = useState<OrderBookItem[]>([]);
  // The order book loads in pages of 30 rows per side, filtered and sorted by the server.
  const [bookMeta, setBookMeta] = useState<Record<BookSide, BookPageMeta>>({
    wts: EMPTY_BOOK_META,
    wtb: EMPTY_BOOK_META,
  });
  const [bookCountries, setBookCountries] = useState<{ code: string; name: string }[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const loadingMoreRef = useRef(false);
  // Bumped by every reload: a page that arrives for older filters is dropped.
  const bookGeneration = useRef(0);
  const [selectedPeriod, setSelectedPeriod] = useState('1m');
  const [selectedTab, setSelectedTab] = useState<'Buy' | 'Sell'>(sideParam === 'wtb' ? 'Buy' : 'Sell');

  // Make an Offer modal state
  const [showMakeOfferModal, setShowMakeOfferModal] = useState(false);
  const [offerAmount, setOfferAmount] = useState('');
  const [offerSubmitted, setOfferSubmitted] = useState(false);
  const [submittedOfferAmount, setSubmittedOfferAmount] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // Watchlist state
  const [isInWatchlist, setIsInWatchlist] = useState(false);
  const [watchlistLoading, setWatchlistLoading] = useState(false);

  // Watch alert state (spec v3, section 8)
  const [watchAlerts, setWatchAlerts] = useState<WatchAlert[]>([]);
  const [alertsSheet, setAlertsSheet] = useState<AlertsSheetStart | null>(null);
  const [remarksBubble, setRemarksBubble] = useState<{
    text: string;
    anchorX: number;
    anchorY: number;
    anchorWidth: number;
    anchorHeight: number;
  } | null>(null);
  const [remarksBubbleSize, setRemarksBubbleSize] = useState<{ width: number; height: number } | null>(null);
  const [locationSearchFocused, setLocationSearchFocused] = useState(false);

  // ScrollView refs for scrolling to inputs
  const locationFilterScrollRef = useRef<ScrollView>(null);
  // Responses that arrive after Back must not be processed: parsing and sorting a large order
  // book on a screen that is being popped kept the JS thread busy and made Back feel slow.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // Detail redesign (spec v3, section 1): period / sort / currency chips, trend + retail chips
  const { currency, setCurrency, rates } = useCurrency();
  const [tablePeriod, setTablePeriod] = useState<TablePeriod>(DEFAULT_TABLE_PERIOD);
  // Each side keeps its own sort: WTS opens on the cheapest offers, WTB on the newest requests.
  const [sortBySide, setSortBySide] = useState<Record<BookSide, SortMode>>(DEFAULT_SORT_BY_SIDE);
  const activeSide: BookSide = selectedTab === 'Buy' ? 'wtb' : 'wts';
  const sortMode = sortBySide[activeSide];
  const setSortMode = useCallback(
    (mode: SortMode) => setSortBySide((prev) => ({ ...prev, [activeSide]: mode })),
    [activeSide]
  );
  // Rows come in pages of 30 (GET /orders/book-page); the next page loads near the end of the
  // table, so opening a watch never downloads or mounts its whole order book.
  const loadMoreRef = useRef<() => void>(() => {});
  const onTableScroll = useCallback((e: { nativeEvent: { layoutMeasurement: { height: number }; contentOffset: { y: number }; contentSize: { height: number } } }) => {
    const { layoutMeasurement, contentOffset, contentSize } = e.nativeEvent;
    if (layoutMeasurement.height + contentOffset.y >= contentSize.height - hp(900)) {
      loadMoreRef.current();
    }
  }, []);
  const sortMenu = useChipMenu();
  const periodMenu = useChipMenu();
  const [showCurrencyPicker, setShowCurrencyPicker] = useState(false);
  const [trend, setTrend] = useState<PriceTrend | null>(null);
  const [retail, setRetail] = useState<RetailComparison | null>(null);
  const [showTrendSheet, setShowTrendSheet] = useState(false);
  const [showRetailSheet, setShowRetailSheet] = useState(false);
  const [allTimeCounts, setAllTimeCounts] = useState<{ wts: number; wtb: number } | null>(null);
  // M2: count-up only on the first appearance of the page
  const [countUp, setCountUp] = useState(true);
  // M5: skeleton rows until the order book has loaded once; M3: rows slide in on that first load.
  const [ordersLoading, setOrdersLoading] = useState(true);
  const [animateRows, setAnimateRows] = useState(true);
  // M1: star / bell only pop + buzz after the user's own tap, not when their state loads.
  const starTapped = useRef(false);
  const bellTapped = useRef(false);

  // N2 / M4: highlighted listings when opened from push / Activity
  const highlightIds = useMemo(
    () => (highlightParam ? String(highlightParam).split(',').map((s) => s.trim()).filter(Boolean) : []),
    [highlightParam]
  );
  const [highlightActive, setHighlightActive] = useState(highlightIds.length > 0);
  const highlightOpacity = useRef(new Animated.Value(1)).current;
  const highlightArmed = useRef(false);
  const highlightScrolled = useRef(false);
  const scrollRef = useRef<ScrollView>(null);
  const tableY = useRef(0);
  const orderSectionY = useRef(0);
  const rowYs = useRef<Record<string, number>>({});
  const rowsOffsetY = useRef(0);
  const reduceMotion = useReduceMotion();

  // Chart interaction state
  const [selectedChartIndex, setSelectedChartIndex] = useState<number | null>(null);

  // V2-off filter state (Location + Year)
  const [showLocationFilter, setShowLocationFilter] = useState(false);
  const [showYearFilter, setShowYearFilter] = useState(false);
  const [selectedLocations, setSelectedLocations] = useState<string[]>([]); // empty = worldwide (all)
  const [selectedMonths, setSelectedMonths] = useState<number[]>([]);
  const [selectedYears, setSelectedYears] = useState<number[]>([]);
  const [showMoreLocations, setShowMoreLocations] = useState(false);
  const [locationSearchQuery, setLocationSearchQuery] = useState('');

  // Get order book filters from context
  const { orderBookFilters } = useFilters();

  // Filter orders based on applied filters
  const filterOrders = useCallback((orders: OrderBookItem[], filters: OrderBookFilterState): OrderBookItem[] => {
    return orders.filter(order => {
      // Price filter
      if (filters.priceMin !== null && (order.price ?? 0) < filters.priceMin) return false;
      if (filters.priceMax !== null && (order.price ?? 0) > filters.priceMax) return false;

      // Location filter
      if (filters.locations.length > 0 && !filters.locations.includes(order.country_code?.toUpperCase())) {
        return false;
      }

      // Condition filter
      // Requests that state no condition stay visible; the filter only hides another condition.
      if (filters.condition.length > 0 && order.condition && !filters.condition.includes(order.condition)) {
        return false;
      }

      // Has box filter
      if (filters.hasBox !== null && order.has_box !== filters.hasBox) {
        return false;
      }

      // Has papers filter
      if (filters.hasPapers !== null && order.has_papers !== filters.hasPapers) {
        return false;
      }

      return true;
    });
  }, []);

  // Filter orders based on active filters
  const filteredBuyOrders = useMemo(() => {
    return filterOrders(buyOrders, orderBookFilters);
  }, [buyOrders, orderBookFilters, filterOrders]);

  const filteredSellOrders = useMemo(() => {
    return filterOrders(sellOrders, orderBookFilters);
  }, [sellOrders, orderBookFilters, filterOrders]);

  // V2-off local filters (Location + Year) applied on top of context filters
  // EU country codes for the EU location filter
  const EU_COUNTRY_CODES = ['AT', 'BE', 'BG', 'HR', 'CY', 'CZ', 'DK', 'EE', 'FI', 'FR', 'DE', 'GR', 'HU', 'IE', 'IT', 'LV', 'LT', 'LU', 'MT', 'NL', 'PL', 'PT', 'RO', 'SK', 'SI', 'ES', 'SE', 'CH', 'GB', 'NO'];

  // All countries A-Z for location search
  const ALL_COUNTRIES: { code: string; name: string }[] = useMemo(() => [
    { code: 'AF', name: 'Afghanistan' }, { code: 'AL', name: 'Albania' }, { code: 'DZ', name: 'Algeria' },
    { code: 'AR', name: 'Argentina' }, { code: 'AM', name: 'Armenia' }, { code: 'AU', name: 'Australia' },
    { code: 'AT', name: 'Austria' }, { code: 'AZ', name: 'Azerbaijan' }, { code: 'BH', name: 'Bahrain' },
    { code: 'BD', name: 'Bangladesh' }, { code: 'BY', name: 'Belarus' }, { code: 'BE', name: 'Belgium' },
    { code: 'BA', name: 'Bosnia and Herzegovina' }, { code: 'BR', name: 'Brazil' }, { code: 'BN', name: 'Brunei' },
    { code: 'BG', name: 'Bulgaria' }, { code: 'KH', name: 'Cambodia' }, { code: 'CA', name: 'Canada' },
    { code: 'CL', name: 'Chile' }, { code: 'CN', name: 'China' }, { code: 'CO', name: 'Colombia' },
    { code: 'HR', name: 'Croatia' }, { code: 'CY', name: 'Cyprus' }, { code: 'CZ', name: 'Czech Republic' },
    { code: 'DK', name: 'Denmark' }, { code: 'EG', name: 'Egypt' }, { code: 'EE', name: 'Estonia' },
    { code: 'FI', name: 'Finland' }, { code: 'FR', name: 'France' }, { code: 'GE', name: 'Georgia' },
    { code: 'DE', name: 'Germany' }, { code: 'GR', name: 'Greece' }, { code: 'HK', name: 'Hong Kong' },
    { code: 'HU', name: 'Hungary' }, { code: 'IS', name: 'Iceland' }, { code: 'IN', name: 'India' },
    { code: 'ID', name: 'Indonesia' }, { code: 'IQ', name: 'Iraq' }, { code: 'IE', name: 'Ireland' },
    { code: 'IL', name: 'Israel' }, { code: 'IT', name: 'Italy' }, { code: 'JP', name: 'Japan' },
    { code: 'JO', name: 'Jordan' }, { code: 'KZ', name: 'Kazakhstan' }, { code: 'KE', name: 'Kenya' },
    { code: 'KW', name: 'Kuwait' }, { code: 'LV', name: 'Latvia' }, { code: 'LB', name: 'Lebanon' },
    { code: 'LT', name: 'Lithuania' }, { code: 'LU', name: 'Luxembourg' }, { code: 'MO', name: 'Macau' },
    { code: 'MY', name: 'Malaysia' }, { code: 'MT', name: 'Malta' }, { code: 'MX', name: 'Mexico' },
    { code: 'MC', name: 'Monaco' }, { code: 'MN', name: 'Mongolia' }, { code: 'MA', name: 'Morocco' },
    { code: 'NL', name: 'Netherlands' }, { code: 'NZ', name: 'New Zealand' }, { code: 'NG', name: 'Nigeria' },
    { code: 'NO', name: 'Norway' }, { code: 'OM', name: 'Oman' }, { code: 'PK', name: 'Pakistan' },
    { code: 'PA', name: 'Panama' }, { code: 'PH', name: 'Philippines' }, { code: 'PL', name: 'Poland' },
    { code: 'PT', name: 'Portugal' }, { code: 'QA', name: 'Qatar' }, { code: 'RO', name: 'Romania' },
    { code: 'RU', name: 'Russia' }, { code: 'SA', name: 'Saudi Arabia' }, { code: 'RS', name: 'Serbia' },
    { code: 'SG', name: 'Singapore' }, { code: 'SK', name: 'Slovakia' }, { code: 'SI', name: 'Slovenia' },
    { code: 'ZA', name: 'South Africa' }, { code: 'KR', name: 'South Korea' }, { code: 'ES', name: 'Spain' },
    { code: 'LK', name: 'Sri Lanka' }, { code: 'SE', name: 'Sweden' }, { code: 'CH', name: 'Switzerland' },
    { code: 'TW', name: 'Taiwan' }, { code: 'TH', name: 'Thailand' }, { code: 'TR', name: 'Turkey' },
    { code: 'UA', name: 'Ukraine' }, { code: 'AE', name: 'UAE' },
    { code: 'GB', name: 'UK' }, { code: 'US', name: 'United States' },
    { code: 'UY', name: 'Uruguay' }, { code: 'UZ', name: 'Uzbekistan' }, { code: 'VN', name: 'Vietnam' },
  ], []);

  // Location, year and month filters, the period and the sort are applied by the server.
  const v2OffFilteredBuyOrders = filteredBuyOrders;
  const v2OffFilteredSellOrders = filteredSellOrders;
  const MAIN_LOCATION_CODES = ['AE', 'US', 'HK', 'GB', 'CH', 'CN'];
  const otherLocations = useMemo(
    () =>
      bookCountries.filter(
        (c) => !MAIN_LOCATION_CODES.includes(c.code) && !EU_COUNTRY_CODES.includes(c.code)
      ),
    [bookCountries]
  );

  const handleWhatsAppChat = useCallback((order: OrderBookItem) => {
    if (!order.whatsapp_phone) return;
    const message = buildWhatsAppOrderMessage({
      orderType: selectedTab === 'Buy' ? 'buy' : 'sell',
      wsCode: order.ws_code || watch?.ws_code || wsCodeParam,
      reference: watch?.reference,
      year: order.year ?? order.year_raw,
      price: order.price,
      currency: order.currency || watch?.currency || 'EUR',
    });
    const url = buildWhatsAppUrl(order.whatsapp_phone, message);
    Linking.openURL(url).catch(() => {
      Alert.alert('Error', 'Could not open WhatsApp. Make sure it is installed.');
    });
  }, [watch, selectedTab, wsCodeParam]);

  // Real price history from sell orders (fetched from backend)
  const [fullPriceHistory, setFullPriceHistory] = useState<{ date: string; price: number }[]>([]);

  // Slice price history based on selected time period
  const getDaysForPeriod = useCallback((period: string): number => {
    switch (period) {
      case '1d': return 1;
      case '7d': return 7;
      case '1m': return 30;
      case '3m': return 90;
      case '1y': return 365;
      default: return 30;
    }
  }, []);

  const filteredPriceHistory = useMemo(() => {
    if (fullPriceHistory.length === 0) return [];
    const days = getDaysForPeriod(selectedPeriod);
    const cutoff = new Date();
    cutoff.setDate(cutoff.getDate() - days);
    const cutoffStr = cutoff.toISOString().split('T')[0];
    const filtered = fullPriceHistory.filter(p => p.date >= cutoffStr);
    // Return just the prices for the chart component
    return filtered.map(p => p.price);
  }, [fullPriceHistory, selectedPeriod, getDaysForPeriod]);

  const loadPriceHistory = async () => {
    if (isGuideActive) return;
    const watchReference = wsCodeParam || reference || id;
    if (!watchReference) return;
    try {
      const encodedRef = encodeURIComponent(watchReference);
      const response = await api.get(`/orders/price-history/${encodedRef}`, {
        params: { days: 365, currency },
      });
      if (!alive.current) return;
      if (response.data?.points) {
        setFullPriceHistory(response.data.points);
      }
    } catch (error) {
      console.log('Could not load price history');
    }
  };

  // Period, sort and the Location / Year filters are applied by the server: reload page one.
  const filtersLoaded = useRef(false);
  useEffect(() => {
    if (!filtersLoaded.current) {
      filtersLoaded.current = true;
      return;
    }
    loadOrderBook();
  }, [tablePeriod, sortBySide, selectedLocations, selectedYears, selectedMonths]);

  // Initial load. The price history only feeds the v2 market chart, so it is not fetched (365
  // days of points) when that section is hidden.
  useEffect(() => {
    loadWatchDetails();
    loadOrderBook();
  }, [id, reference]);

  useEffect(() => {
    if (!v2Enabled) return;
    const task = InteractionManager.runAfterInteractions(() => loadPriceHistory());
    return () => task.cancel();
  }, [id, reference, v2Enabled, currency]);

  // Reload when the screen comes BACK into focus (e.g. after creating an order). The first focus
  // is skipped: it fires on mount too, which loaded everything (incl. the full order book) twice.
  const focusedOnce = useRef(false);
  useFocusEffect(
    useCallback(() => {
      if (!focusedOnce.current) {
        focusedOnce.current = true;
        return;
      }
      loadWatchDetails();
      loadOrderBook();
      if (v2Enabled) loadPriceHistory();
    }, [id, reference, v2Enabled])
  );

  // Check watchlist status when authentication changes or reference changes (not needed for the
  // first frame, so it waits for the push animation).
  useEffect(() => {
    const task = InteractionManager.runAfterInteractions(() => checkWatchlistStatus());
    return () => task.cancel();
  }, [id, reference, isAuthenticated]);

  // Alerts of this watch (GET /watch-alerts/{ws_code})
  const fetchAlerts = async () => {
    if (!watch?.ws_code || !isAuthenticated || isGuideActive) return;
    try {
      setWatchAlerts(await fetchAlertsForWatch(watch.ws_code));
    } catch {
      setWatchAlerts([]);
    }
  };

  useEffect(() => {
    fetchAlerts();
  }, [watch?.ws_code]);

  const detailWsCode = watch.ws_code || wsCodeParam || null;
  // Home "Recently viewed" (H1)
  useTrackRecentlyViewed(isAuthenticated && !isGuideActive ? detailWsCode : null);

  // Trend chip: WTS median change over the table period (GET /market/detail/{ws}/trend)
  useEffect(() => {
    if (!detailWsCode || isGuideActive) return;
    let cancelled = false;
    api
      .get(`/market/detail/${encodeURIComponent(detailWsCode)}/trend`, {
        params: { period: toTrendPeriod(tablePeriod), currency },
      })
      .then((res) => {
        if (!cancelled) setTrend(res.data as PriceTrend);
      })
      .catch(() => {
        if (!cancelled) setTrend(null);
      });
    return () => {
      cancelled = true;
    };
  }, [detailWsCode, tablePeriod, currency, isGuideActive]);

  // Retail chip: average market vs. retail (GET /market/detail/{ws}/retail)
  useEffect(() => {
    if (!detailWsCode || isGuideActive) return;
    let cancelled = false;
    api
      .get(`/market/detail/${encodeURIComponent(detailWsCode)}/retail`, { params: { currency } })
      .then((res) => {
        if (!cancelled) setRetail(res.data as RetailComparison);
      })
      .catch(() => {
        if (!cancelled) setRetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [detailWsCode, currency, isGuideActive]);

  // M2: numbers count up only on the first appearance – switch it off once data is shown.
  useEffect(() => {
    if (!loading && countUp) {
      const t = setTimeout(() => setCountUp(false), 700);
      return () => clearTimeout(t);
    }
  }, [loading, countUp]);

  // M3 plays once per page: stop animating rows shortly after the first load (tab switches,
  // filter changes and refreshes then show rows directly).
  useEffect(() => {
    if (!ordersLoading && animateRows) {
      const t = setTimeout(() => setAnimateRows(false), 1000);
      return () => clearTimeout(t);
    }
  }, [ordersLoading, animateRows]);

  /** Price of a listing converted into the app currency (falls back to usd_price). */
  const convertedPrice = useCallback(
    (order: OrderBookItem): number | null => {
      if (order.price == null) return null;
      const direct = convertAmount(order.price, order.currency || 'EUR', currency, rates);
      if (direct !== null) return direct;
      if (order.usd_price != null) return convertAmount(order.usd_price, 'USD', currency, rates);
      return null;
    },
    [currency, rates]
  );

  // N2 / M4: scroll to the first highlighted listing once the table has rendered.
  const scrollToHighlight = useCallback(
    (firstId: string) => {
      if (highlightScrolled.current) return;
      const rowY = rowYs.current[firstId];
      if (rowY === undefined) return;
      highlightScrolled.current = true;
      const y = Math.max(0, tableY.current + rowsOffsetY.current + rowY - hp(160));
      scrollRef.current?.scrollTo({ y, animated: !reduceMotion });
      // Arm the "fade on first interaction" only after the programmatic scroll has settled.
      setTimeout(() => {
        highlightArmed.current = true;
      }, 700);
    },
    [reduceMotion]
  );

  /** The mark stays until the user scrolls or taps, then fades out over ≈1 s (no timer). */
  const dismissHighlight = useCallback(() => {
    if (!highlightActive || !highlightArmed.current) return;
    highlightArmed.current = false;
    if (reduceMotion) {
      setHighlightActive(false);
      return;
    }
    Animated.timing(highlightOpacity, {
      toValue: 0,
      duration: 1000,
      easing: Easing.out(Easing.quad),
      useNativeDriver: true,
    }).start(() => setHighlightActive(false));
  }, [highlightActive, reduceMotion, highlightOpacity]);

  const checkWatchlistStatus = async () => {
    if (isGuideActive) return;
    if (!isAuthenticated) return;

    // If navigated from default watchlist (not user's watchlist), don't show as saved
    // User needs to explicitly add it to their watchlist
    if (fromUserWatchlist === 'false') {
      setIsInWatchlist(false);
      return;
    }

    try {
      const response = await api.get('/profile/watchlist');
      if (response.data && Array.isArray(response.data)) {
        const watchWsCode = wsCodeParam || watch.ws_code;
        const watchReference = reference || id;
        const isInList = response.data.some((item: any) =>
          item.ws_code === watchWsCode
        );
        setIsInWatchlist(isInList);
      }
    } catch (error) {
      console.log('Could not check watchlist status');
    }
  };

  const toggleWatchlist = async () => {
    if (!isAuthenticated) {
      router.push('/(auth)/login');
      return;
    }

    const watchWsCode = wsCodeParam || watch.ws_code || '';
    const ref = reference || watch.reference || id || '';

    const wasInWatchlist = isInWatchlist;
    starTapped.current = true;
    // Optimistic update — toggle immediately for responsive UI
    setIsInWatchlist(!wasInWatchlist);
    setWatchlistLoading(true);
    try {
      if (wasInWatchlist) {
        // Remove from watchlist — try ws_code first, fall back to reference for old records
        try {
          await api.delete(`/profile/watchlist/${encodeURIComponent(watchWsCode)}`);
        } catch {
          await api.delete(`/profile/watchlist/${encodeURIComponent(ref)}`);
        }
      } else {
        // Add to watchlist
        await api.post('/profile/watchlist', {
          brand: watch.brand || brand,
          model: watch.model || model,
          reference: ref,
          ws_code: watchWsCode,
          watch_id: id,
        });
      }
    } catch (error) {
      // Revert on failure
      setIsInWatchlist(wasInWatchlist);
      console.error('Failed to update watchlist:', error);
    } finally {
      setWatchlistLoading(false);
    }
  };

  /** Bell: AL8 list when the watch has alerts, otherwise AL1 (new alert). */
  const openAlerts = () => {
    if (!isAuthenticated) {
      router.push('/(auth)/login');
      return;
    }
    if (!detailWsCode) return;
    setAlertsSheet(watchAlerts.length > 0 ? { mode: 'list' } : { mode: 'new' });
  };

  const loadWatchDetails = async () => {
    if (isGuideActive) { setWatch(GUIDE_MOCK_WATCH_DETAILS); setLoading(false); return; }
    try {
      // Use ws_code first (unique per variant), then reference, then id
      const watchIdentifier = wsCodeParam || reference || '';

      if (watchIdentifier) {
        // Encode to handle special characters in URLs (e.g., 5711/1A-010)
        const encodedReference = encodeURIComponent(watchIdentifier);

        // Try aggregated endpoint — backend tries ws_code first, then reference
        const response = await api.get(`/market/aggregated/${encodedReference}`);
      if (!alive.current) return;
        if (response.data) {
          const data = response.data;
          setWatch({
            id: data.reference, // Use reference as ID for aggregated data
            brand: data.brand,
            model: data.model,
            reference: data.reference || '',
            ws_code: data.ws_code,
            image: data.cover_image,
            imageThumbnail: data.cover_image_thumbnail || undefined,
            currency: data.currency || 'EUR',
            marketPriceMin: data.lowest_order_price || data.admin_price || 0,
            marketPriceMax: data.admin_price || data.display_price || 0,
            priceChange: data.price_change || 0,
            bestBid: 0, // Will be populated from order book
            bestAsk: data.lowest_order_price || 0,
            spread: 0,
            priceHistory: data.price_history || [],
            wtsCount: data.wts_count || 0,
            wtbCount: data.wtb_count || 0,
          });
          return; // Success, exit early
        }
      }

      // If no reference or aggregated lookup failed, try by ID
      // Only try this if id looks like it could be a valid MongoDB ObjectId or watch reference
      if (id) {
        const encodedId = encodeURIComponent(id);
        const response = await api.get(`/market/watches/${encodedId}`);
      if (!alive.current) return;
        if (response.data) {
          setWatch({
            id: response.data.id,
            brand: response.data.brand,
            model: response.data.model,
            reference: response.data.reference || '',
            ws_code: response.data.ws_code,
            image: response.data.cover_image,
            imageThumbnail: response.data.cover_image_thumbnail || undefined,
            currency: response.data.currency || 'EUR',
            marketPriceMin: response.data.price || 0,
            marketPriceMax: response.data.price || 0,
            priceChange: response.data.price_change || 0,
            bestBid: 0,
            bestAsk: response.data.price || 0,
            spread: 0,
            priceHistory: response.data.price_history || [],
          });
        }
      }
    } catch (error) {
      // If all lookups fail, use the passed brand/model params if available
      // This handles default watchlist items that don't have a matching Watch document
      if (brand && model) {
        setWatch({
          id: id || '',
          brand: brand,
          model: model,
          reference: reference || '',
          ws_code: wsCodeParam || undefined,
          image: undefined,
          currency: 'EUR',
          marketPriceMin: 0,
          marketPriceMax: 0,
          priceChange: 0,
          bestBid: 0,
          bestAsk: 0,
          spread: 0,
          priceHistory: [],
        });
      } else {
        console.error('Failed to load watch details');
      }
    } finally {
      setLoading(false);
    }
  };

  const bookParams = (side: BookSide, offset: number) => ({
    side,
    offset,
    limit: ROW_PAGE,
    range: tablePeriod,
    sort: sortBySide[side],
    locations: selectedLocations.join(',') || undefined,
    years: selectedYears.join(',') || undefined,
    months: selectedMonths.join(',') || undefined,
    highlight: highlightIds.join(',') || undefined,
  });
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const sideMetaOf = (d: any): BookPageMeta => ({
    total: d?.total ?? 0,
    hasMore: !!d?.has_more,
    sideTotal: d?.side_total ?? 0,
    start: d?.offset ?? 0,
  });
  const bookPath = () => `/orders/book-page/${encodeURIComponent(wsCodeParam || reference || id || '')}`;

  /** First page of both sides (30 rows each) and the numbers around the table. */
  const loadOrderBook = async () => {
    const generation = ++bookGeneration.current;
    if (isGuideActive) {
      setBuyOrders(GUIDE_MOCK_BUY_ORDERS);
      setSellOrders(GUIDE_MOCK_SELL_ORDERS);
      setBookMeta({
        wts: { total: GUIDE_MOCK_SELL_ORDERS.length, hasMore: false, sideTotal: GUIDE_MOCK_SELL_ORDERS.length, start: 0 },
        wtb: { total: GUIDE_MOCK_BUY_ORDERS.length, hasMore: false, sideTotal: GUIDE_MOCK_BUY_ORDERS.length, start: 0 },
      });
      setOrdersLoading(false);
      return;
    }
    try {
      // From a push / Activity: open at the marked listing (a few rows above it and a page
      // below) instead of loading and mounting every row before it.
      const context = highlightIds.length > 0 ? HIGHLIGHT_CONTEXT : undefined;
      const [sellRes, buyRes] = await Promise.all([
        api.get(bookPath(), { params: { ...bookParams('wts', 0), context } }),
        api.get(bookPath(), { params: { ...bookParams('wtb', 0), context } }),
      ]);
      if (!alive.current || generation !== bookGeneration.current) return;
      const sell = sellRes.data;
      const buy = buyRes.data;
      const formattedSellOrders: OrderBookItem[] = (sell?.items || []).map(toOrderBookItem);
      const formattedBuyOrders: OrderBookItem[] = (buy?.items || []).map(toOrderBookItem);
      setSellOrders(formattedSellOrders);
      setBuyOrders(formattedBuyOrders);
      setBookMeta({ wts: sideMetaOf(sell), wtb: sideMetaOf(buy) });

      const summary = sell?.summary || buy?.summary;
      if (summary) {
        setAllTimeCounts({ wts: summary.wts_count_all_time ?? 0, wtb: summary.wtb_count_all_time ?? 0 });
        setBookCountries(Array.isArray(summary.countries) ? summary.countries : []);
        // Best bid / ask (active offers only), in the offer's own currency as before.
        const bestAsk = summary.lowest_ask ?? 0;
        const bestBid = summary.highest_bid ?? 0;
        setWatch(prev => ({
          ...prev,
          bestAsk,
          bestBid,
          currency: summary.lowest_ask_currency || prev.currency,
          marketPriceMin: bestAsk || prev.marketPriceMin,
          spread: bestAsk && bestBid ? bestAsk - bestBid : 0,
        }));
      }
      // Opened from a push / Activity without a side: open the tab that holds the listing.
      if (highlightIds.length > 0 && !sideParam && !highlightScrolled.current) {
        const holder = sell?.highlight_side || buy?.highlight_side;
        if (holder === 'wtb') setSelectedTab('Buy');
        else if (holder === 'wts') setSelectedTab('Sell');
      }
    } catch (error) {
      if (generation !== bookGeneration.current) return;
      // Order book fetch failed - set empty arrays (no fallback to mock data)
      console.error('Failed to load order book:', error);
      setBuyOrders([]);
      setSellOrders([]);
      setBookMeta({ wts: EMPTY_BOOK_META, wtb: EMPTY_BOOK_META });
    } finally {
      if (generation === bookGeneration.current) setOrdersLoading(false);
    }
  };

  /** Next 30 rows of the open tab. */
  const loadMoreOrders = async () => {
    const side: BookSide = selectedTab === 'Buy' ? 'wtb' : 'wts';
    const loaded = side === 'wtb' ? buyOrders.length : sellOrders.length;
    if (v2Enabled || isGuideActive || ordersLoading || loadingMoreRef.current || !bookMeta[side].hasMore) return;
    const generation = bookGeneration.current;
    loadingMoreRef.current = true;
    setLoadingMore(true);
    try {
      const { data } = await api.get(bookPath(), { params: bookParams(side, bookMeta[side].start + loaded) });
      if (!alive.current || generation !== bookGeneration.current) return;
      const next: OrderBookItem[] = (data?.items || []).map(toOrderBookItem);
      const append = (prev: OrderBookItem[]) => {
        const seen = new Set(prev.map((o) => o.id));
        return [...prev, ...next.filter((o) => !seen.has(o.id))];
      };
      if (side === 'wtb') setBuyOrders(append);
      else setSellOrders(append);
      setBookMeta((prev) => ({
        ...prev,
        [side]: { ...prev[side], total: data?.total ?? prev[side].total, hasMore: !!data?.has_more },
      }));
    } catch (error) {
      console.error('Failed to load more listings:', error);
    } finally {
      loadingMoreRef.current = false;
      setLoadingMore(false);
    }
  };
  loadMoreRef.current = loadMoreOrders;

  // Rows prepended above the visible ones must not push the screen down: the content grows by
  // the new rows' height and the scroll position follows it.
  const scrollYRef = useRef(0);
  const contentHRef = useRef(0);
  const keepPositionFrom = useRef<number | null>(null);
  const onContentSize = useCallback((_w: number, h: number) => {
    if (keepPositionFrom.current !== null) {
      const grew = h - keepPositionFrom.current;
      keepPositionFrom.current = null;
      if (grew > 0) scrollRef.current?.scrollTo({ y: scrollYRef.current + grew, animated: false });
    }
    contentHRef.current = h;
  }, []);

  /** The 30 rows above the first loaded one (opened at a highlighted listing). */
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const loadEarlierOrders = async () => {
    const side: BookSide = selectedTab === 'Buy' ? 'wtb' : 'wts';
    const start = bookMeta[side].start;
    if (start <= 0 || loadingEarlier) return;
    const generation = bookGeneration.current;
    const from = Math.max(0, start - ROW_PAGE);
    setLoadingEarlier(true);
    try {
      const { data } = await api.get(bookPath(), {
        params: { ...bookParams(side, from), limit: start - from, highlight: undefined },
      });
      if (!alive.current || generation !== bookGeneration.current) return;
      const earlier: OrderBookItem[] = (data?.items || []).map(toOrderBookItem);
      const prepend = (prev: OrderBookItem[]) => {
        const seen = new Set(prev.map((o) => o.id));
        return [...earlier.filter((o) => !seen.has(o.id)), ...prev];
      };
      keepPositionFrom.current = contentHRef.current;
      if (side === 'wtb') setBuyOrders(prepend);
      else setSellOrders(prepend);
      setBookMeta((prev) => ({ ...prev, [side]: { ...prev[side], start: from } }));
    } catch (error) {
      console.error('Failed to load earlier listings:', error);
    } finally {
      setLoadingEarlier(false);
    }
  };

  // Currency-aware formatting helpers
  const currencyPrefix = watch.currency !== 'EUR' ? `${watch.currency} ` : '€';

  // Stats format: symbol AFTER number with period as thousands separator (e.g., "104.500€" or "HKD 104.500")
  // Returns "-" for 0, null, or undefined values
  const formatPriceEurAfter = (price: number | null | undefined) => {
    if (price == null || price === 0) return '-';
    if (watch.currency !== 'EUR') return `${watch.currency} ${price.toLocaleString('de-DE')}`;
    return `${price.toLocaleString('de-DE')}€`;
  };

  // Price format: symbol BEFORE number (e.g., "€104,500" or "HKD 104,500")
  const formatPriceEurBefore = (price: number | null | undefined) => {
    if (price == null) return '-';
    return `${currencyPrefix}${price.toLocaleString('de-DE')}`;
  };

  // Market price range format (e.g., "€51,000 - €156,460" or "HKD 51,000 - HKD 156,460")
  const formatPriceRange = (min: number, max: number) => {
    if (min === max || !max || !min) {
      return `${currencyPrefix}${(min || max).toLocaleString('de-DE')}`;
    }
    return `${currencyPrefix}${min.toLocaleString('de-DE')} - ${currencyPrefix}${max.toLocaleString('de-DE')}`;
  };

  // No +/- sign - icon and color indicate direction (per Figma)
  // European format with comma as decimal separator (e.g., "0,05%")
  const formatPriceChange = (change: number) => {
    return `${Math.abs(change).toFixed(2).replace('.', ',')}%`;
  };

  // Format offer input - allows numbers only and formats with period separator
  const formatOfferInput = (text: string) => {
    const numericValue = text.replace(/[^0-9]/g, '');
    if (numericValue) {
      return parseInt(numericValue, 10).toLocaleString('de-DE');
    }
    return '';
  };

  // Handle offer amount change
  const handleOfferChange = (text: string) => {
    const formatted = formatOfferInput(text);
    setOfferAmount(formatted);
  };

  // Handle Place Buy Order button press
  const handlePlaceBuyOrder = useCallback(() => {
    if (!isAuthenticated) {
      router.push('/(auth)/login');
      return;
    }
    setShowMakeOfferModal(true);
  }, [isAuthenticated]);

  // Handle submitting the offer - navigate to create listing page with buy order
  const handleSubmitOffer = useCallback(() => {
    if (!offerAmount) return;

    // Close modal
    setShowMakeOfferModal(false);

    // Parse the price from formatted string (remove thousand separators)
    const priceValue = offerAmount.replace(/\./g, '');

    // Navigate to create listing page with buy order parameters
    router.push({
      pathname: '/listing/create',
      params: {
        brand: watch.brand,
        model: watch.model,
        reference: watch.reference,
        price: priceValue,
        orderType: 'buy',
      },
    });
  }, [offerAmount, watch]);

  // Close offer modal and reset state
  const handleCloseOfferModal = useCallback(() => {
    setShowMakeOfferModal(false);
    setTimeout(() => {
      setOfferSubmitted(false);
      setOfferAmount('');
      setSubmittedOfferAmount('');
    }, 300);
  }, []);

  // Handle Place Sell Order button press - navigate to create listing
  const handlePlaceSellOrder = useCallback(() => {
    if (!isAuthenticated) {
      router.push('/(auth)/login');
      return;
    }
    router.push({
      pathname: '/listing/create',
      params: {
        brand: watch.brand,
        model: watch.model,
        reference: watch.reference,
        suggestedPrice: watch.bestAsk.toString(),
      },
    });
  }, [isAuthenticated, watch]);

  return (
    <View style={styles.container} onTouchStart={highlightActive ? dismissHighlight : undefined}>
      <ScrollView
        ref={scrollRef}
        style={styles.scrollView}
        contentContainerStyle={styles.scrollContent}
        showsVerticalScrollIndicator={false}
        onScrollBeginDrag={highlightActive ? dismissHighlight : undefined}
        onScroll={v2Enabled ? undefined : (e) => {
          scrollYRef.current = e.nativeEvent.contentOffset.y;
          onTableScroll(e);
        }}
        onContentSizeChange={onContentSize}
        scrollEventThrottle={64}
      >
        {/* Hero Image with gradient background that extends to price section */}
        <View style={styles.heroContainer}>
          {/* Gray gradient background */}
          <LinearGradient
            colors={['#FAFAFA', '#F0F0F0']}
            locations={[0.067, 1]}
            style={styles.heroGradient}
          />
          {watch.image ? (
            <Image
              source={{ uri: watch.image }}
              placeholder={watch.imageThumbnail ? { uri: watch.imageThumbnail } : undefined}
              style={styles.heroImage}
              resizeMode="contain"
              priority="high"
            />
          ) : (
            <View style={styles.heroPlaceholder}>
              <LogoIcon size={sp(80)} color="rgba(33, 33, 33, 0.15)" />
            </View>
          )}

          {/* Header overlay */}
          <SafeAreaView style={styles.headerOverlay} edges={['top']}>
            <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
              <BackArrow />
            </TouchableOpacity>
            <View style={styles.titleContainer}>
              <Text style={styles.headerTitle}>{watch.brand} {watch.model}</Text>
              <Text style={styles.headerSubtitle}>{watch.ws_code || wsCodeParam || watch.reference}</Text>
            </View>
          </SafeAreaView>

          {/* Price Info - inside hero container so gray bg extends behind it */}
          <View style={styles.priceSection}>
            {v2Enabled ? (
              <>
                <View style={styles.priceInfo}>
                  <Text style={styles.priceLabel}>Market Price</Text>
                  <Text style={styles.priceValue}>
                    {formatPriceRange(watch.marketPriceMin, watch.marketPriceMax)}
                  </Text>
                </View>
                <View style={[styles.changeTag, watch.priceChange >= 0 ? styles.changeTagPositive : styles.changeTagNegative]}>
                  {watch.priceChange >= 0 ? (
                    <TrendUpIcon color="#4AA078" />
                  ) : (
                    <TrendDownIcon color="#D35741" />
                  )}
                  <Text style={[styles.changeText, watch.priceChange >= 0 ? styles.changeTextPositive : styles.changeTextNegative]}>
                    {formatPriceChange(watch.priceChange)}
                  </Text>
                </View>
              </>
            ) : (
              <View style={{ gap: hp(10) }}>
                <View style={{ flexDirection: 'row', alignItems: 'center', gap: wp(8) }}>
                  <View style={{ backgroundColor: 'rgba(74,160,120,0.1)', paddingHorizontal: wp(12), paddingVertical: hp(6), borderRadius: sp(99) }}>
                    <CountUpText
                      value={allTimeCounts?.wts ?? watch.wtsCount ?? sellOrders.length}
                      format={(v) => `WTS ${formatCount(v)}`}
                      animate={countUp}
                      style={{ fontFamily: 'HankenGrotesk_600SemiBold', fontSize: fp(14), color: '#4AA078' }}
                    />
                  </View>
                  <View style={{ backgroundColor: 'rgba(91,155,213,0.1)', paddingHorizontal: wp(12), paddingVertical: hp(6), borderRadius: sp(99) }}>
                    <CountUpText
                      value={allTimeCounts?.wtb ?? watch.wtbCount ?? buyOrders.length}
                      format={(v) => `WTB ${formatCount(v)}`}
                      animate={countUp}
                      style={{ fontFamily: 'HankenGrotesk_600SemiBold', fontSize: fp(14), color: '#5B9BD5' }}
                    />
                  </View>
                </View>
                {/* Trend chip (4) + retail chip (5) – spec 1.1 */}
                <View style={styles.insightRow}>
                  <TrendChip
                    change={trend?.enough_data === false ? null : trend?.wts_change_pct}
                    series={
                      trend
                        ? (trend.fresh?.series?.length ?? 0) >= 2
                          ? trend.fresh.series
                          : trend.used?.series ?? null
                        : null
                    }
                    onPress={() => setShowTrendSheet(true)}
                  />
                  <RetailChip
                    pct={retail && retail.status === 'ok' ? retail.avg_vs_retail_pct : null}
                    onPress={() => setShowRetailSheet(true)}
                  />
                </View>
              </View>
            )}
          </View>
        </View>


        {/* Action Buttons */}
        {v2Enabled && <View style={styles.actionButtons}>
          <TouchableOpacity
            style={styles.actionButton}
            onPress={() => router.push({
              pathname: '/market/order-book',
              params: {
                reference: watch.ws_code || watch.reference,
                brand: watch.brand,
                model: watch.model,
              },
            })}
          >
            <View style={styles.actionIconContainer}>
              <OrderBookIcon />
            </View>
            <Text style={styles.actionLabel}>Order Book</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.actionButton} onPress={() => router.push('/market/filters')}>
            <View style={styles.actionIconContainer}>
              <FilterIcon />
              {hasActiveOrderBookFilters() && (
                <View style={styles.filterBadge}>
                  <Text style={styles.filterBadgeText}>{getOrderBookFilterCount()}</Text>
                </View>
              )}
            </View>
            <Text style={styles.actionLabel}>Filters</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={styles.actionButton}
            onPress={toggleWatchlist}
            disabled={watchlistLoading}
          >
            <View style={[styles.actionIconContainer, isInWatchlist && styles.actionIconContainerActive]}>
              <StarIcon key={isInWatchlist ? 'filled' : 'empty'} filled={isInWatchlist} />
            </View>
            <Text style={styles.actionLabel}>{isInWatchlist ? 'Saved' : 'Watchlist'}</Text>
          </TouchableOpacity>
          {v2Enabled && (
            <TouchableOpacity
              style={styles.actionButton}
              onPress={() => router.push('/social-search')}
            >
              <View style={styles.actionIconContainer}>
                <SocialSearchIcon />
              </View>
              <Text style={styles.actionLabel}>Social Search</Text>
            </TouchableOpacity>
          )}
        </View>}

        {/* V2-Off Filters (Location + Year) */}
        {!v2Enabled && (
          <View style={styles.v2OffFiltersSection}>
            <View style={{ flexDirection: 'row', alignItems: 'center' }}>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ flex: 1 }} contentContainerStyle={styles.v2OffFiltersRow}>
                <TouchableOpacity
                  style={[styles.v2OffFilterButton, selectedLocations.length > 0 && styles.v2OffFilterButtonActive]}
                  onPress={() => setShowLocationFilter(true)}
                >
                  <Text style={[styles.v2OffFilterButtonText, selectedLocations.length > 0 && styles.v2OffFilterButtonTextActive]}>
                    {selectedLocations.length > 0 ? selectedLocations.map(c => ({ EU: 'EU', AE: 'UAE', US: 'US', HK: 'HK', GB: 'UK' }[c] || c)).join(', ') : 'Location'}
                  </Text>
                  {selectedLocations.length > 0 && (
                    <TouchableOpacity
                      onPress={() => setSelectedLocations([])}
                      hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                    >
                      <Svg width={14} height={14} viewBox="0 0 16 16" fill="none">
                        <Path d="M4 4L12 12M12 4L4 12" stroke="#212121" strokeWidth={1.5} strokeLinecap="round" />
                      </Svg>
                    </TouchableOpacity>
                  )}
                </TouchableOpacity>
                <TouchableOpacity
                  style={[styles.v2OffFilterButton, (selectedYears.length > 0 || selectedMonths.length > 0) && styles.v2OffFilterButtonActive]}
                  onPress={() => setShowYearFilter(true)}
                >
                  <Text style={[styles.v2OffFilterButtonText, (selectedYears.length > 0 || selectedMonths.length > 0) && styles.v2OffFilterButtonTextActive]}>
                    {selectedYears.length > 0 || selectedMonths.length > 0
                      ? `${selectedMonths.length > 0 ? selectedMonths.map(m => String(m).padStart(2, '0')).join(', ') + '/' : ''}${selectedYears.length > 0 ? selectedYears.join(', ') : 'All'}`
                      : 'Year'}
                  </Text>
                  {(selectedYears.length > 0 || selectedMonths.length > 0) && (
                    <TouchableOpacity
                      onPress={() => { setSelectedYears([]); setSelectedMonths([]); }}
                      hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                    >
                      <Svg width={14} height={14} viewBox="0 0 16 16" fill="none">
                        <Path d="M4 4L12 12M12 4L4 12" stroke="#212121" strokeWidth={1.5} strokeLinecap="round" />
                      </Svg>
                    </TouchableOpacity>
                  )}
                </TouchableOpacity>
              </ScrollView>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: wp(12), marginLeft: wp(10) }}>
                <TouchableOpacity
                  onPress={openAlerts}
                  hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                  accessibilityLabel="Alerts"
                >
                  <PopIcon active={watchAlerts.length > 0} wiggle armed={bellTapped.current}>
                    <DetailBellIcon filled={watchAlerts.length > 0} />
                  </PopIcon>
                </TouchableOpacity>
                <TouchableOpacity
                  onPress={toggleWatchlist}
                  disabled={watchlistLoading}
                  hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                  accessibilityLabel={isInWatchlist ? 'Remove from watchlist' : 'Add to watchlist'}
                >
                  <PopIcon active={isInWatchlist} armed={starTapped.current}>
                    <DetailStarIcon filled={isInWatchlist} />
                  </PopIcon>
                </TouchableOpacity>
              </View>
            </View>
          </View>
        )}

        {/* Market Section */}
        {v2Enabled && <View style={styles.section}>
          <Text style={styles.sectionTitle}>Market</Text>

          {/* Bid/Ask/Spread - € AFTER number per Figma */}
          {v2Enabled && (
            <View style={styles.marketStats}>
              <View style={styles.statBox}>
                <Text style={styles.statValue}>{formatPriceEurAfter(watch.bestBid)}</Text>
                <Text style={styles.statLabel}>Best Bid</Text>
              </View>
              <View style={styles.statBox}>
                <Text style={styles.statValue}>{formatPriceEurAfter(watch.bestAsk)}</Text>
                <Text style={styles.statLabel}>Best Ask</Text>
              </View>
              <View style={styles.statBox}>
                <Text style={styles.statValue}>{formatPriceEurAfter(watch.spread)}</Text>
                <Text style={styles.statLabel}>Spread</Text>
              </View>
            </View>
          )}

          {/* Price tooltip - shows selected chart point or latest order book data */}
          {(filteredPriceHistory.length > 0 || sellOrders.length > 0 || buyOrders.length > 0) && (
            <View style={styles.priceTooltip}>
              <Text style={styles.tooltipPrice}>
                {(() => {
                  // If a chart point is selected, show that price
                  if (selectedChartIndex !== null && filteredPriceHistory[selectedChartIndex] !== undefined) {
                    return formatPriceEurBefore(filteredPriceHistory[selectedChartIndex]);
                  }
                  // Otherwise show latest order book price (using order's own currency)
                  if (sellOrders.length > 0 && sellOrders[0].price != null) {
                    const o = sellOrders[0];
                    const prefix = o.currency && o.currency !== 'EUR' ? `${o.currency} ` : '€';
                    return `${prefix}${o.price!.toLocaleString('de-DE')}`;
                  }
                  if (buyOrders.length > 0 && buyOrders[0].price != null) {
                    const o = buyOrders[0];
                    const prefix = o.currency && o.currency !== 'EUR' ? `${o.currency} ` : '€';
                    return `${prefix}${o.price!.toLocaleString('de-DE')}`;
                  }
                  return formatPriceEurBefore(
                    filteredPriceHistory.length > 0
                      ? filteredPriceHistory[filteredPriceHistory.length - 1]
                      : 0
                  );
                })()}
              </Text>
              <Text style={styles.tooltipDate}>
                {(() => {
                  // If a chart point is selected, calculate and show that date
                  if (selectedChartIndex !== null && filteredPriceHistory.length > 0) {
                    // Calculate the date based on index and selected period
                    const today = new Date();
                    const totalDays = (() => {
                      switch (selectedPeriod) {
                        case '1d': return 1;
                        case '7d': return 7;
                        case '1m': return 30;
                        case '3m': return 90;
                        case '1y': return 365;
                        default: return 30;
                      }
                    })();
                    // Calculate how many days ago this point represents
                    const daysAgo = totalDays - Math.round((selectedChartIndex / (filteredPriceHistory.length - 1)) * totalDays);
                    const pointDate = new Date(today);
                    pointDate.setDate(today.getDate() - daysAgo);
                    return pointDate.toLocaleDateString('en-US', {
                      month: 'short',
                      day: 'numeric',
                      year: 'numeric',
                    }).toUpperCase().replace(',', '.');
                  }
                  // Otherwise show latest order book date
                  const dateStr = sellOrders.length > 0
                    ? sellOrders[0].date
                    : buyOrders.length > 0
                      ? buyOrders[0].date
                      : '';
                  if (!dateStr || dateStr === '-') return '';
                  // Parse date from DD.MM.YY format and format as "MMM DD. YYYY"
                  const parts = dateStr.split('.');
                  if (parts.length !== 3) return dateStr;
                  const [day, month, year] = parts;
                  const fullYear = parseInt(year) > 50 ? `19${year}` : `20${year}`;
                  const date = new Date(`${fullYear}-${month}-${day}`);
                  if (isNaN(date.getTime())) return dateStr;
                  return date.toLocaleDateString('en-US', {
                    month: 'short',
                    day: 'numeric',
                    year: 'numeric',
                  }).toUpperCase().replace(',', '.');
                })()}
              </Text>
            </View>
          )}

          {/* Chart */}
          <View style={styles.chartContainer}>
            <PriceChart
              data={filteredPriceHistory}
              width={SCREEN_WIDTH - wp(32)}
              height={hp(200)}
              selectedIndex={selectedChartIndex}
              onSelectIndex={setSelectedChartIndex}
            />
          </View>

          {/* Time period selector */}
          <View style={styles.periodSelector}>
            {TIME_PERIODS.map((period) => (
              <TouchableOpacity
                key={period}
                style={[styles.periodButton, selectedPeriod === period && styles.periodButtonActive]}
                onPress={() => {
                  setSelectedPeriod(period);
                  setSelectedChartIndex(null); // Reset selection when period changes
                }}
              >
                <Text style={[styles.periodText, selectedPeriod === period && styles.periodTextActive]}>
                  {period}
                </Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>}

        {/* Order Book Section */}
        <View
          style={styles.section}
          onLayout={(e) => {
            orderSectionY.current = e.nativeEvent.layout.y;
          }}
        >
          {v2Enabled && <Text style={styles.sectionTitle}>Order Book</Text>}

          {/* Tab Selector */}
          <GuideTarget id="order-book" radius={sp(20)}>
          <View style={styles.tabSelector}>
            <TouchableOpacity
              style={[styles.tab, selectedTab === 'Sell' && styles.tabActive]}
              onPress={() => setSelectedTab('Sell')}
            >
              <Text style={[styles.tabText, selectedTab === 'Sell' && styles.tabTextActive]}>WTS</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.tab, selectedTab === 'Buy' && styles.tabActive]}
              onPress={() => setSelectedTab('Buy')}
            >
              <Text style={[styles.tabText, selectedTab === 'Buy' && styles.tabTextActive]}>WTB</Text>
            </TouchableOpacity>
          </View>
          </GuideTarget>

          {/* Toolbar: sort (2) · period (1) · currency (3) – spec 1.1 */}
          {!v2Enabled && (
            <View style={styles.toolbarRow}>
              <ToolbarChip
                icon="sort"
                label={sortMode === 'cheapest' ? 'Cheapest' : 'Newest'}
                dark={sortMenu.isOpen}
                onPress={sortMenu.open}
                accessibilityLabel="Sort"
              />
              <ToolbarChip
                icon="clock"
                label={periodLabel(tablePeriod)}
                dark={periodMenu.isOpen}
                onPress={periodMenu.open}
                accessibilityLabel="Period"
              />
              <ToolbarChip
                icon="exchange"
                label={currency}
                onPress={() => setShowCurrencyPicker(true)}
                accessibilityLabel="Currency"
              />
            </View>
          )}

          {/* Order Book Table */}
          {(() => {
            const rawOrders = selectedTab === 'Buy' ? v2OffFilteredBuyOrders : v2OffFilteredSellOrders;
            // Already filtered, sorted and paged by the server.
            const currentOrders = rawOrders;
            const sideMeta = bookMeta[selectedTab === 'Buy' ? 'wtb' : 'wts'];
            const hasRemarks = !v2Enabled;
            const highlightIndex = currentOrders.findIndex((o) => highlightIds.includes(o.id));
            const firstHighlight = highlightIndex >= 0 ? currentOrders[highlightIndex].id : undefined;
            const shownRows = v2Enabled ? currentOrders.slice(0, 5) : currentOrders;
            return (<View
              style={styles.orderBookTable}
              onLayout={(e) => {
                tableY.current = orderSectionY.current + e.nativeEvent.layout.y;
              }}
            >
            {/* Header */}
            <View style={styles.tableHeader}>
              <Text style={[styles.tableHeaderCell, { flex: v2Enabled ? 1 : 0.8, textAlign: 'center' }]}>{v2Enabled ? 'Market' : 'Location'}</Text>
              <Text style={[styles.tableHeaderCell, { flex: v2Enabled ? 1 : 0.8, textAlign: 'center' }]}>Details</Text>
              {hasRemarks && <Text style={[styles.tableHeaderCell, { flex: 0.8, textAlign: 'center' }]}>Remarks</Text>}
              <Text style={[styles.tableHeaderCell, { flex: v2Enabled ? 1 : 1, textAlign: 'center' }]}>{!v2Enabled && selectedTab === 'Buy' ? 'Target' : 'Price'}</Text>
              <Text style={[styles.tableHeaderCell, { flex: v2Enabled ? 0.7 : 0.55, textAlign: 'center' }]}>Chat</Text>
            </View>

            {!v2Enabled && !ordersLoading && sideMeta.start > 0 ? (
              <View style={styles.loadMoreRow}>
                {loadingEarlier ? (
                  <ActivityIndicator color="#999999" />
                ) : (
                  <TouchableOpacity onPress={loadEarlierOrders} hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}>
                    <Text style={styles.loadMoreText}>
                      Show {sideMeta.start} listing{sideMeta.start === 1 ? '' : 's'} above
                    </Text>
                  </TouchableOpacity>
                )}
              </View>
            ) : null}

            {/* Rows - use dynamic data from API with filters applied */}
            <SkeletonCrossFade
              loading={ordersLoading}
              skeleton={<OrderRowsSkeleton />}
              onLayout={(e) => {
                rowsOffsetY.current = e.nativeEvent.layout.y;
              }}
            >
            {currentOrders.length === 0 ? (
              <View style={styles.orderBookEmptyState}>
                <Text style={styles.orderBookEmptyText}>
                  {sideMeta.sideTotal > 0
                    ? selectedLocations.length > 0 || selectedYears.length > 0 || selectedMonths.length > 0
                      ? 'No listings match these filters'
                      : 'No listings in this period'
                    : `No ${selectedTab === 'Buy' ? 'WTB' : 'WTS'} listings for this watch yet`}
                </Text>
              </View>
            ) : (
              shownRows.map((order, index) => (
                <StaggerIn
                  key={order.id || index}
                  index={index}
                  animate={animateRows}
                  onLayout={(e) => {
                    if (!order.id) return;
                    rowYs.current[order.id] = e.nativeEvent.layout.y;
                    if (order.id === firstHighlight && highlightActive) {
                      setTimeout(() => scrollToHighlight(order.id), 60);
                    }
                  }}
                >
                <View style={[styles.tableRow, index % 2 === 0 && styles.tableRowAlt, order.expired && { opacity: 0.55 }]}>
                  {/* N2 / M4 highlight: light blue row with a 4 pt blue bar on the left */}
                  {highlightActive && highlightIds.includes(order.id) ? (
                    <Animated.View
                      pointerEvents="none"
                      style={[styles.rowHighlight, { opacity: highlightOpacity }]}
                    >
                      <View style={styles.rowHighlightBar} />
                    </Animated.View>
                  ) : null}
                  <View style={[styles.tableCell, { flex: v2Enabled ? 1 : 0.8, alignItems: 'center' }]}>
                    <CountryFlag countryCode={order.country_code} size={14} />
                    <Text style={[styles.tableCellText, { fontSize: fp(11), textAlign: 'center', marginTop: hp(2), color: v2Enabled ? '#212121' : '#999999' }]}>
                      {v2Enabled ? order.country_code?.toUpperCase() : (order.country_name || order.country_code?.toUpperCase())}
                    </Text>
                  </View>
                  <View style={[styles.tableCell, { flex: v2Enabled ? 1 : 0.8, alignItems: 'center' }]}>
                    {!!order.condition && (
                      <Text style={[styles.tableCellText, { textAlign: 'center' }]}>{order.condition}</Text>
                    )}
                    <Text style={[styles.tableCellText, { textAlign: 'center', fontSize: fp(11), color: '#999999' }]}>{order.date}</Text>
                    {!!order.firm_order && (
                      <View style={{ backgroundColor: 'rgba(212,175,55,0.15)', paddingHorizontal: wp(6), paddingVertical: hp(1), borderRadius: sp(6), marginTop: hp(2) }}>
                        <Text style={[styles.tableCellText, { fontSize: fp(10), color: '#8A6D00' }]}>{t('orders.soldOrder')}</Text>
                      </View>
                    )}
                  </View>
                  {hasRemarks && (
                    <View style={[styles.tableCell, { flex: 0.8, alignItems: 'center' }]}>
                      {order.remarks ? (() => {
                        const parts = splitRemarks(order.remarks);
                        const isMulti = parts.length > 1;
                        let seeAllRef: any = null;
                        return (
                          <View style={{ alignItems: 'center' }}>
                            <View style={{ backgroundColor: 'rgba(33,33,33,0.06)', paddingHorizontal: wp(6), paddingVertical: hp(2), borderRadius: sp(6) }}>
                              <Text style={[styles.tableCellText, { textAlign: 'center', fontSize: fp(10), color: '#555555' }]} numberOfLines={2}>
                                {parts[0]}
                              </Text>
                            </View>
                            {isMulti && (
                              <TouchableOpacity
                                ref={(r) => { seeAllRef = r; }}
                                onPress={() => {
                                  if (seeAllRef && typeof seeAllRef.measureInWindow === 'function') {
                                    seeAllRef.measureInWindow((x: number, y: number, w: number, h: number) => {
                                      setRemarksBubbleSize(null);
                                      setRemarksBubble({ text: order.remarks!, anchorX: x, anchorY: y, anchorWidth: w, anchorHeight: h });
                                    });
                                  } else {
                                    setRemarksBubbleSize(null);
                                    setRemarksBubble({ text: order.remarks!, anchorX: 0, anchorY: 0, anchorWidth: 0, anchorHeight: 0 });
                                  }
                                }}
                                activeOpacity={0.6}
                                hitSlop={{ top: 6, bottom: 6, left: 6, right: 6 }}
                                style={{ marginTop: hp(3) }}
                              >
                                <Text style={{ fontFamily: 'HankenGrotesk_500Medium', fontSize: fp(10), color: '#5B9BD5' }}>
                                  See all (+{parts.length - 1})
                                </Text>
                              </TouchableOpacity>
                            )}
                          </View>
                        );
                      })() : (
                        <Text style={[styles.tableCellText, { textAlign: 'center', fontSize: fp(11), color: '#CCCCCC' }]}>-</Text>
                      )}
                    </View>
                  )}
                  <View style={[styles.tableCell, { flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: wp(4) }]}>
                    {order.price == null ? (
                      <Text style={[styles.tableCellText, { textAlign: 'center', fontSize: fp(11), color: '#CCCCCC' }]}>-</Text>
                    ) : v2Enabled ? (
                      <Text style={[styles.tableCellTextBold, { textAlign: 'center' }]}>
                        {order.currency && order.currency !== 'EUR'
                          ? `${order.currency} ${order.price.toLocaleString('de-DE')}`
                          : formatPriceEurBefore(order.price)}
                      </Text>
                    ) : (
                      <>
                        {/* Price column (6): original bold, converted small and grey */}
                        <Text style={[styles.tableCellTextBold, { textAlign: 'center' }]} numberOfLines={1} adjustsFontSizeToFit>
                          {formatPrice(order.price, order.currency || 'EUR')}
                        </Text>
                        {(order.currency || 'EUR').replace('USDT', 'USD') !== currency && convertedPrice(order) !== null ? (
                          <Text style={styles.priceApprox} numberOfLines={1}>
                            {formatApprox(convertedPrice(order), currency)}
                          </Text>
                        ) : null}
                      </>
                    )}
                  </View>
                  <View style={{ flex: v2Enabled ? 0.7 : 0.55, alignItems: 'center', justifyContent: 'center', paddingVertical: hp(6) }}>
                    {/* Chat column (7): neutral speech bubble, opens WhatsApp with the dealer */}
                    <TouchableOpacity
                      onPress={() => handleWhatsAppChat(order)}
                      disabled={!order.whatsapp_phone}
                      hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
                      accessibilityLabel="Chat with dealer"
                      style={!order.whatsapp_phone ? { opacity: 0.3 } : undefined}
                    >
                      <ChatBubbleIcon size={v2Enabled ? sp(22) : sp(28)} />
                    </TouchableOpacity>
                    {!v2Enabled && order.created_at && formatAge(order.created_at) ? (
                      <View style={styles.ageTag}>
                        <View
                          style={[
                            styles.ageDot,
                            { backgroundColor: AGE_TONE_COLORS[ageTone(order.created_at)].dot },
                          ]}
                        />
                        <Text
                          style={[
                            styles.ageText,
                            { color: AGE_TONE_COLORS[ageTone(order.created_at)].text },
                          ]}
                        >
                          {formatAge(order.created_at)}
                        </Text>
                      </View>
                    ) : null}
                  </View>
                </View>
                </StaggerIn>
              ))
            )}
            </SkeletonCrossFade>
            {!v2Enabled && !ordersLoading && sideMeta.hasMore ? (
              <View style={styles.loadMoreRow}>
                {loadingMore ? (
                  <ActivityIndicator color="#999999" />
                ) : (
                  <TouchableOpacity onPress={loadMoreOrders} hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}>
                    <Text style={styles.loadMoreText}>
                      Show more ({Math.max(sideMeta.total - sideMeta.start - currentOrders.length, 0)})
                    </Text>
                  </TouchableOpacity>
                )}
              </View>
            ) : null}
          </View>); })()}

          {/* See Order Book Button */}
          {v2Enabled && (
            <TouchableOpacity
              style={styles.seeOrderBookButton}
              onPress={() => router.push({
                pathname: '/market/order-book',
                params: {
                  reference: watch.ws_code || watch.reference,
                  brand: watch.brand,
                  model: watch.model,
                },
              })}
            >
              <Text style={styles.seeOrderBookText}>See Order Book</Text>
              <ArrowRightIcon />
            </TouchableOpacity>
          )}
        </View>

        {/* Bottom spacing for action bar */}
        <View style={{ height: hp(120) }} />
      </ScrollView>

      {/* Bottom Action Bar with gradient fade */}
      <LinearGradient
        colors={['rgba(255,255,255,0)', '#FFFFFF']}
        locations={[0, 0.55]}
        style={[styles.bottomBar, !v2Enabled && { paddingTop: hp(20), paddingBottom: hp(40) }]}
      >
        {v2Enabled ? (
          <View style={styles.bottomBarContent}>
            <GuideTarget id="place-orders" radius={sp(24)} style={{ flex: 1 }}>
            <View style={styles.orderButtons}>
              <TouchableOpacity style={styles.buyButton} onPress={handlePlaceBuyOrder}>
                <Text style={styles.orderButtonText} numberOfLines={1}>Place Buy Order</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.sellButton} onPress={handlePlaceSellOrder}>
                <Text style={styles.orderButtonText} numberOfLines={1}>Place Sell Order</Text>
              </TouchableOpacity>
            </View>
            </GuideTarget>
          </View>
        ) : (
          <View style={{ height: sp(42) }} />
        )}
        {v2Enabled && (
          <GuideTarget id="ai-assistant" radius={sp(30)}>
          <TouchableOpacity style={styles.aiButtonOuter} onPress={() => router.push('/chat/ai')}>
            <View style={styles.aiButtonInner}>
              <SparkleIcon />
            </View>
          </TouchableOpacity>
          </GuideTarget>
        )}
      </LinearGradient>

      {/* Make an Offer Modal */}
      <SheetModal
        visible={showMakeOfferModal}
        onClose={handleCloseOfferModal}
        sheetStyle={styles.offerModalContent}
      >
        <View>
            {/* Modal Header */}
            <View style={styles.offerModalHeader}>
              <Text style={styles.offerModalTitle}>Make an offer</Text>
              <TouchableOpacity
                style={styles.offerModalCloseButton}
                onPress={handleCloseOfferModal}
              >
                <CloseIcon />
              </TouchableOpacity>
            </View>

            {!offerSubmitted ? (
              <>
                {/* Watch Info */}
                <View style={styles.offerWatchInfo}>
                  <View style={styles.offerWatchImageContainer}>
                    {watch.image ? (
                      <Image source={{ uri: watch.image }} style={styles.offerWatchImage} />
                    ) : (
                      <LogoIcon size={sp(30)} color="rgba(33, 33, 33, 0.2)" />
                    )}
                  </View>
                  <View style={styles.offerWatchDetails}>
                    <Text style={styles.offerWatchName}>{watch.brand} {watch.model}</Text>
                    <Text style={styles.offerWatchPrice}>
                      {formatPriceRange(watch.marketPriceMin, watch.marketPriceMax)}
                    </Text>
                  </View>
                </View>

                {/* Offer Input */}
                <View style={styles.offerInputSection}>
                  <Text style={styles.offerInputLabel}>Your offer</Text>
                  <View style={styles.offerInputContainer}>
                    <Text style={styles.offerInputCurrency}>{watch.currency === 'EUR' ? '€' : watch.currency}</Text>
                    <TextInput
                      style={styles.offerInput}
                      value={offerAmount}
                      onChangeText={handleOfferChange}
                      keyboardType="numeric"
                      placeholder="0"
                      placeholderTextColor="#C7C7CC"
                    />
                  </View>
                </View>

                {/* Submit Button */}
                <TouchableOpacity
                  style={[styles.offerSubmitButton, (!offerAmount || submitting) && styles.offerSubmitButtonDisabled]}
                  onPress={handleSubmitOffer}
                  disabled={!offerAmount || submitting}
                >
                  {submitting ? (
                    <LoadingAnimation size="small" />
                  ) : (
                    <Text style={styles.offerSubmitButtonText}>Make an offer</Text>
                  )}
                </TouchableOpacity>
              </>
            ) : (
              /* Offer Submitted State */
              <View style={styles.offerSubmittedContainer}>
                <View style={styles.offerSubmittedIconContainer}>
                  <CheckIcon size={sp(32)} color="#4A90D9" />
                </View>
                <Text style={styles.offerSubmittedText}>Offer sent</Text>
                <Text style={styles.offerSubmittedAmount}>{watch.currency === 'EUR' ? '€' : watch.currency + ' '}{submittedOfferAmount}</Text>
              </View>
            )}
        </View>
      </SheetModal>

      {/* Location Filter Modal */}
      <Modal
        visible={showLocationFilter}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => { setShowLocationFilter(false); setLocationSearchQuery(''); setLocationSearchFocused(false); }}
      >
        <SafeAreaView style={{ flex: 1, backgroundColor: '#FFFFFF' }} edges={['top']}>
          {/* Header */}
          <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'center', paddingHorizontal: wp(16), paddingVertical: hp(12), borderBottomWidth: 1, borderBottomColor: '#F0F0F0', position: 'relative' }}>
            <Text style={{ fontFamily: 'HankenGrotesk_600SemiBold', fontSize: fp(18), color: '#212121' }}>Location</Text>
            <TouchableOpacity onPress={() => { setShowLocationFilter(false); setLocationSearchQuery(''); setLocationSearchFocused(false); }} style={{ position: 'absolute', right: wp(16), padding: hp(8) }}>
              <Svg width={20} height={20} viewBox="0 0 24 24" fill="none">
                <Path d="M18 6L6 18M6 6l12 12" stroke="#212121" strokeWidth={2} strokeLinecap="round" />
              </Svg>
            </TouchableOpacity>
          </View>

          {/* Selected location chips */}
          {selectedLocations.length > 0 && (
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: wp(6), paddingHorizontal: wp(20), paddingTop: hp(12), paddingBottom: hp(4) }}>
              {selectedLocations.map(code => {
                const country = ALL_COUNTRIES.find(c => c.code === code);
                const label = code === 'EU' ? 'EU' : (country?.name || code);
                return (
                  <TouchableOpacity
                    key={code}
                    onPress={() => setSelectedLocations(prev => prev.filter(c => c !== code))}
                    style={{ flexDirection: 'row', alignItems: 'center', gap: wp(4), backgroundColor: '#F0F0F0', borderRadius: sp(99), paddingHorizontal: wp(10), paddingVertical: hp(5) }}
                  >
                    {code === 'EU' ? <Text style={{ fontSize: fp(13) }}>🇪🇺</Text> : <CountryFlag countryCode={code} size={13} />}
                    <Text style={{ fontFamily: 'HankenGrotesk_500Medium', fontSize: fp(12), color: '#212121' }}>{label}</Text>
                    <Svg width={10} height={10} viewBox="0 0 16 16" fill="none">
                      <Path d="M4 4L12 12M12 4L4 12" stroke="#666" strokeWidth={1.5} strokeLinecap="round" />
                    </Svg>
                  </TouchableOpacity>
                );
              })}
            </View>
          )}

          {/* Search input — pinned above list when focused */}
          {locationSearchFocused && (
            <View style={{ paddingHorizontal: wp(20), paddingVertical: hp(10) }}>
              <TextInput
                style={{ height: hp(40), borderWidth: 1, borderColor: '#E5E5E5', borderRadius: sp(10), paddingHorizontal: wp(12), fontFamily: 'HankenGrotesk_500Medium', fontSize: fp(14), color: '#212121' }}
                placeholder="Search country..."
                placeholderTextColor="#8E8E93"
                value={locationSearchQuery}
                onChangeText={setLocationSearchQuery}
                autoCapitalize="none"
                autoCorrect={false}
                autoFocus
                onBlur={() => { setLocationSearchFocused(false); setLocationSearchQuery(''); }}
              />
            </View>
          )}

          <ScrollView ref={locationFilterScrollRef} style={{ flex: 1, paddingHorizontal: wp(20) }} showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
            {locationSearchFocused ? (
              /* Search results */
              ALL_COUNTRIES
                .filter(c => locationSearchQuery.trim().length === 0 || c.name.toLowerCase().includes(locationSearchQuery.toLowerCase().trim()))
                .map((loc) => {
                  const isSelected = selectedLocations.includes(loc.code);
                  return (
                    <TouchableOpacity
                      key={loc.code}
                      style={styles.filterModalOption}
                      onPress={() => {
                        setSelectedLocations(prev =>
                          prev.includes(loc.code)
                            ? prev.filter(c => c !== loc.code)
                            : [...prev, loc.code]
                        );
                      }}
                    >
                      <CountryFlag countryCode={loc.code} size={20} />
                      <Text style={[styles.filterModalOptionText, isSelected && styles.filterModalOptionTextActive]}>{loc.name}</Text>
                      {isSelected && (
                        <View style={styles.filterModalCheckmark}>
                          <Svg width={16} height={16} viewBox="0 0 24 24" fill="none">
                            <Path d="M20 6L9 17L4 12" stroke="#212121" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
                          </Svg>
                        </View>
                      )}
                    </TouchableOpacity>
                  );
                })
            ) : (
              /* Default locations list + search input at bottom */
              <>
                {[
                  { code: '', name: 'Worldwide', icon: '🌐' },
                  { code: 'EU', name: 'EU', icon: '🇪🇺' },
                  { code: 'HK', name: 'Hong Kong' },
                  { code: 'AE', name: 'UAE' },
                  { code: 'GB', name: 'UK' },
                  { code: 'US', name: 'United States' },
                  { code: 'CH', name: 'Switzerland' },
                  { code: 'CN', name: 'China' },
                ].map((loc) => {
                  const isWorldwide = loc.code === '';
                  const isSelected = isWorldwide ? selectedLocations.length === 0 : selectedLocations.includes(loc.code);
                  return (
                    <TouchableOpacity
                      key={loc.code || 'worldwide'}
                      style={styles.filterModalOption}
                      onPress={() => {
                        if (isWorldwide) {
                          setSelectedLocations([]);
                        } else {
                          setSelectedLocations(prev =>
                            prev.includes(loc.code)
                              ? prev.filter(c => c !== loc.code)
                              : [...prev, loc.code]
                          );
                        }
                      }}
                    >
                      {loc.icon ? (
                        <Text style={styles.filterModalOptionIcon}>{loc.icon}</Text>
                      ) : (
                        <CountryFlag countryCode={loc.code} size={20} />
                      )}
                      <Text style={[styles.filterModalOptionText, isSelected && styles.filterModalOptionTextActive]}>{loc.name}</Text>
                      {isSelected && (
                        <View style={styles.filterModalCheckmark}>
                          <Svg width={16} height={16} viewBox="0 0 24 24" fill="none">
                            <Path d="M20 6L9 17L4 12" stroke="#212121" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
                          </Svg>
                        </View>
                      )}
                    </TouchableOpacity>
                  );
                })}

                {/* Separator + Search input below China */}
                <View style={{ height: 1, backgroundColor: '#E5E5E5', marginVertical: hp(8) }} />
                <TouchableOpacity
                  style={{ height: hp(40), borderWidth: 1, borderColor: '#E5E5E5', borderRadius: sp(10), paddingHorizontal: wp(12), justifyContent: 'center' }}
                  onPress={() => setLocationSearchFocused(true)}
                  activeOpacity={0.7}
                >
                  <Text style={{ fontFamily: 'HankenGrotesk_500Medium', fontSize: fp(14), color: '#8E8E93' }}>Search country...</Text>
                </TouchableOpacity>
              </>
            )}
          </ScrollView>

          {/* Apply button */}
          {!locationSearchFocused && (
            <View style={{ paddingHorizontal: wp(16), paddingVertical: hp(16), borderTopWidth: 1, borderTopColor: '#F0F0F0' }}>
              <TouchableOpacity
                style={{ backgroundColor: '#212121', borderRadius: sp(99), paddingVertical: hp(14), alignItems: 'center' }}
                onPress={() => { setShowLocationFilter(false); setLocationSearchQuery(''); setLocationSearchFocused(false); }}
              >
                <Text style={{ fontFamily: 'HankenGrotesk_600SemiBold', fontSize: fp(16), color: '#FFFFFF' }}>Apply</Text>
              </TouchableOpacity>
            </View>
          )}
        </SafeAreaView>
      </Modal>

      {/* Detail redesign sheets: sort / period menus, currency, price trend, retail, alerts */}
      <ChipMenu<SortMode>
        anchor={sortMenu.anchor}
        options={[
          { value: 'cheapest', label: 'Cheapest first' },
          { value: 'newest', label: 'Newest first' },
        ]}
        selected={sortMode}
        onSelect={setSortMode}
        onClose={sortMenu.close}
      />
      <ChipMenu<TablePeriod>
        anchor={periodMenu.anchor}
        options={TABLE_PERIODS.map((p) => ({ value: p.value, label: `${p.label} · ${p.long}` }))}
        selected={tablePeriod}
        onSelect={setTablePeriod}
        onClose={periodMenu.close}
      />
      <CurrencyPickerSheet
        visible={showCurrencyPicker}
        selected={currency}
        onClose={() => setShowCurrencyPicker(false)}
        onSelect={(next) => {
          setCurrency(next);
        }}
      />
      <PriceTrendSheet
        visible={showTrendSheet}
        onClose={() => setShowTrendSheet(false)}
        wsCode={detailWsCode}
        initialPeriod={toTrendPeriod(tablePeriod)}
      />
      <RetailPricesSheet
        visible={showRetailSheet}
        onClose={() => setShowRetailSheet(false)}
        wsCode={detailWsCode}
        onLoaded={setRetail}
      />
      {alertsSheet && detailWsCode ? (
        <AlertsSheet
          visible={alertsSheet !== null}
          onClose={() => setAlertsSheet(null)}
          wsCode={detailWsCode}
          alerts={watchAlerts}
          start={alertsSheet}
          onChanged={() => {
            bellTapped.current = true;
            fetchAlerts();
          }}
        />
      ) : null}

      {/* Year Filter Modal */}
      <SheetModal
        visible={showYearFilter}
        onClose={() => setShowYearFilter(false)}
        maxHeightPercent={0.7}
        sheetStyle={styles.filterModalContent}
      >
          <View style={{ flexShrink: 1 }}>
            <View style={styles.filterModalHandle} />
            <Text style={styles.filterModalTitle}>Month / Year</Text>

            <View style={styles.yearFilterColumns}>
              {/* Month column */}
              <View style={styles.yearFilterColumn}>
                <Text style={styles.yearFilterColumnHeader}>Month</Text>
                <ScrollView style={styles.yearFilterScroll} showsVerticalScrollIndicator={false}>
                  <TouchableOpacity
                    style={[styles.yearFilterItem, selectedMonths.length === 0 && styles.yearFilterItemActive]}
                    onPress={() => setSelectedMonths([])}
                  >
                    <Text style={[styles.yearFilterItemText, selectedMonths.length === 0 && styles.yearFilterItemTextActive]}>All</Text>
                  </TouchableOpacity>
                  {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                    <TouchableOpacity
                      key={m}
                      style={[styles.yearFilterItem, selectedMonths.includes(m) && styles.yearFilterItemActive]}
                      onPress={() => setSelectedMonths(prev => prev.includes(m) ? prev.filter(x => x !== m) : [...prev, m])}
                    >
                      <Text style={[styles.yearFilterItemText, selectedMonths.includes(m) && styles.yearFilterItemTextActive]}>
                        {String(m).padStart(2, '0')}
                      </Text>
                    </TouchableOpacity>
                  ))}
                </ScrollView>
              </View>

              {/* Year column */}
              <View style={styles.yearFilterColumn}>
                <Text style={styles.yearFilterColumnHeader}>Year</Text>
                <ScrollView style={styles.yearFilterScroll} showsVerticalScrollIndicator={false}>
                  <TouchableOpacity
                    style={[styles.yearFilterItem, selectedYears.length === 0 && styles.yearFilterItemActive]}
                    onPress={() => setSelectedYears([])}
                  >
                    <Text style={[styles.yearFilterItemText, selectedYears.length === 0 && styles.yearFilterItemTextActive]}>All</Text>
                  </TouchableOpacity>
                  {Array.from({ length: 12 }, (_, i) => 2026 - i).map((y) => (
                    <TouchableOpacity
                      key={y}
                      style={[styles.yearFilterItem, selectedYears.includes(y) && styles.yearFilterItemActive]}
                      onPress={() => setSelectedYears(prev => prev.includes(y) ? prev.filter(x => x !== y) : [...prev, y])}
                    >
                      <Text style={[styles.yearFilterItemText, selectedYears.includes(y) && styles.yearFilterItemTextActive]}>
                        {y}
                      </Text>
                    </TouchableOpacity>
                  ))}
                </ScrollView>
              </View>
            </View>

            <TouchableOpacity
              style={styles.yearFilterApplyButton}
              onPress={() => setShowYearFilter(false)}
            >
              <Text style={styles.yearFilterApplyText}>Apply</Text>
            </TouchableOpacity>
          </View>
      </SheetModal>

      {/* Remarks tooltip — chat-bubble anchored to the tapped pill */}
      <Modal
        visible={remarksBubble !== null}
        transparent
        animationType="fade"
        onRequestClose={() => setRemarksBubble(null)}
      >
        <TouchableOpacity
          activeOpacity={1}
          onPress={() => setRemarksBubble(null)}
          style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.18)' }}
        >
          {remarksBubble && (() => {
            const screen = Dimensions.get('window');
            const bubbleMaxWidth = screen.width - wp(24);
            const sideMargin = wp(12);
            const tailSize = sp(7);
            const gap = hp(8);
            const anchorCenterX = remarksBubble.anchorX + remarksBubble.anchorWidth / 2;
            const measured = remarksBubbleSize !== null;
            const w = measured ? (remarksBubbleSize as { width: number; height: number }).width : 0;
            const h = measured ? (remarksBubbleSize as { width: number; height: number }).height : 0;
            let left = measured ? anchorCenterX - w / 2 : sideMargin;
            if (measured) {
              if (left < sideMargin) left = sideMargin;
              if (left + w > screen.width - sideMargin) left = screen.width - sideMargin - w;
            }
            const placeAbove = measured
              ? remarksBubble.anchorY - h - gap > hp(60)
              : true;
            const top = measured
              ? (placeAbove
                  ? remarksBubble.anchorY - h - gap
                  : remarksBubble.anchorY + remarksBubble.anchorHeight + gap)
              : remarksBubble.anchorY;
            const tailLeft = measured
              ? Math.max(sp(14), Math.min(w - sp(14) - tailSize * 2, anchorCenterX - left - tailSize))
              : 0;
            const parts = splitRemarks(remarksBubble.text);
            return (
              <View
                pointerEvents="box-none"
                style={{ position: 'absolute', left, top, maxWidth: bubbleMaxWidth, alignSelf: 'flex-start', opacity: measured ? 1 : 0 }}
                onLayout={(e) => {
                  const { width: nw, height: nh } = e.nativeEvent.layout;
                  if (
                    remarksBubbleSize === null ||
                    Math.abs(remarksBubbleSize.width - nw) > 0.5 ||
                    Math.abs(remarksBubbleSize.height - nh) > 0.5
                  ) {
                    setRemarksBubbleSize({ width: nw, height: nh });
                  }
                }}
              >
                <TouchableOpacity activeOpacity={1} onPress={() => {}}>
                  {/* Top tail (when bubble is below the row) */}
                  {!placeAbove && (
                    <>
                      <View
                        style={{
                          position: 'absolute',
                          top: -tailSize,
                          left: tailLeft,
                          width: 0, height: 0,
                          borderLeftWidth: tailSize, borderRightWidth: tailSize, borderBottomWidth: tailSize,
                          borderLeftColor: 'transparent', borderRightColor: 'transparent',
                          borderBottomColor: '#F5F5F5',
                        }}
                      />
                      <View
                        style={{
                          position: 'absolute',
                          top: -tailSize + 1.5,
                          left: tailLeft,
                          width: 0, height: 0,
                          borderLeftWidth: tailSize, borderRightWidth: tailSize, borderBottomWidth: tailSize,
                          borderLeftColor: 'transparent', borderRightColor: 'transparent',
                          borderBottomColor: '#FFFFFF',
                        }}
                      />
                    </>
                  )}
                  <View
                    style={{
                      backgroundColor: '#FFFFFF',
                      borderRadius: sp(14),
                      borderWidth: 1,
                      borderColor: '#F5F5F5',
                      paddingHorizontal: wp(12),
                      paddingVertical: hp(10),
                      shadowColor: '#000',
                      shadowOpacity: 0.12,
                      shadowRadius: 10,
                      shadowOffset: { width: 0, height: 4 },
                      elevation: 6,
                    }}
                  >
                    <View style={{ flexDirection: 'row', flexWrap: 'wrap', marginRight: -wp(6), marginBottom: -hp(6) }}>
                      {parts.map((part, i) => (
                        <View
                          key={i}
                          style={{
                            backgroundColor: 'rgba(33,33,33,0.06)',
                            paddingHorizontal: wp(10),
                            paddingVertical: hp(5),
                            borderRadius: sp(99),
                            marginRight: wp(6),
                            marginBottom: hp(6),
                          }}
                        >
                          <Text style={{ fontFamily: 'HankenGrotesk_500Medium', fontSize: fp(12), color: '#212121' }}>
                            {part}
                          </Text>
                        </View>
                      ))}
                    </View>
                  </View>
                  {/* Bottom tail (when bubble is above the row) */}
                  {placeAbove && (
                    <>
                      <View
                        style={{
                          position: 'absolute',
                          bottom: -tailSize,
                          left: tailLeft,
                          width: 0, height: 0,
                          borderLeftWidth: tailSize, borderRightWidth: tailSize, borderTopWidth: tailSize,
                          borderLeftColor: 'transparent', borderRightColor: 'transparent',
                          borderTopColor: '#F5F5F5',
                        }}
                      />
                      <View
                        style={{
                          position: 'absolute',
                          bottom: -tailSize + 1.5,
                          left: tailLeft,
                          width: 0, height: 0,
                          borderLeftWidth: tailSize, borderRightWidth: tailSize, borderTopWidth: tailSize,
                          borderLeftColor: 'transparent', borderRightColor: 'transparent',
                          borderTopColor: '#FFFFFF',
                        }}
                      />
                    </>
                  )}
                </TouchableOpacity>
              </View>
            );
          })()}
        </TouchableOpacity>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  loadMoreRow: { alignItems: 'center', justifyContent: 'center', paddingVertical: hp(14) },
  loadMoreText: { fontSize: fp(14), color: '#3478F6', fontWeight: '600' },
  insightRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: wp(8),
  },
  toolbarRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: wp(8),
    marginTop: -hp(4),
    marginBottom: hp(12),
  },
  rowHighlight: {
    ...StyleSheet.absoluteFillObject,
    backgroundColor: '#E4EEFB',
  },
  rowHighlightBar: {
    position: 'absolute',
    left: 0,
    top: 0,
    bottom: 0,
    width: 4,
    backgroundColor: '#3478F6',
  },
  priceApprox: {
    fontFamily: 'HankenGrotesk_400Regular',
    fontSize: fp(10),
    color: '#8E8E93',
    textAlign: 'center',
    marginTop: hp(2),
  },
  ageTag: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    marginTop: hp(4),
  },
  ageDot: {
    width: 5,
    height: 5,
    borderRadius: 2.5,
    backgroundColor: '#FF3B30',
  },
  ageText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: 10,
    color: '#D70015',
  },
  container: {
    flex: 1,
    backgroundColor: '#FFFFFF',
  },
  scrollView: {
    flex: 1,
  },
  scrollContent: {
    paddingBottom: hp(24),
  },
  heroContainer: {
    height: hp(525), // Extended to include price section (matches Figma 525px)
    position: 'relative',
  },
  heroGradient: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
  },
  heroImage: {
    width: '77%',
    height: '59%',
    alignSelf: 'center',
    marginTop: hp(130),
  },
  heroPlaceholder: {
    width: '77%',
    height: '59%',
    alignSelf: 'center',
    marginTop: hp(130),
    justifyContent: 'center',
    alignItems: 'center',
  },
  headerOverlay: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    paddingHorizontal: wp(16),
    paddingTop: hp(8),
  },
  backButton: {
    width: sp(44),
    height: sp(44),
    borderRadius: sp(999),
    backgroundColor: '#F8F8F8',
    justifyContent: 'center',
    alignItems: 'center',
  },
  titleContainer: {
    marginLeft: wp(60),
    marginTop: hp(-38),
  },
  headerTitle: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(17),
    fontWeight: '600',
    color: '#333333',
    lineHeight: fp(22),
  },
  headerSubtitle: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(12),
    color: '#999999',
    marginTop: hp(4),
    lineHeight: fp(14),
    letterSpacing: 0.12,
  },
  priceSection: {
    position: 'absolute',
    bottom: 0,
    left: 0,
    right: 0,
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: wp(16),
    paddingVertical: hp(16),
  },
  priceInfo: {
    gap: hp(4),
  },
  priceLabel: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(14),
    color: '#212121',
    letterSpacing: 0.07,
  },
  priceValue: {
    fontFamily: 'HankenGrotesk_700Bold',
    fontSize: fp(18),
    color: '#212121',
    letterSpacing: 0.09,
  },
  changeTag: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: wp(4),
    paddingHorizontal: wp(12),
    paddingVertical: hp(8),
    borderRadius: sp(99),
  },
  changeTagPositive: {
    backgroundColor: 'rgba(74, 160, 120, 0.15)',
    borderWidth: 1,
    borderColor: '#4AA078',
  },
  changeTagNegative: {
    backgroundColor: 'rgba(217, 4, 41, 0.15)',
    borderWidth: 1,
    borderColor: '#D90429',
  },
  changeText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(16),
    lineHeight: fp(21),  // 16 * 1.3
  },
  changeTextPositive: {
    color: '#4AA078',
  },
  changeTextNegative: {
    color: '#D90429',
  },
  actionButtons: {
    flexDirection: 'row',
    justifyContent: 'space-around',
    paddingHorizontal: wp(8),
    paddingTop: hp(24),
    paddingBottom: hp(0),
  },
  actionButton: {
    alignItems: 'center',
    gap: hp(11),
    width: wp(96),
  },
  actionIconContainer: {
    width: sp(53),
    height: sp(53),
    borderRadius: sp(26.5),
    backgroundColor: 'rgba(33, 33, 33, 0.05)',
    justifyContent: 'center',
    alignItems: 'center',
    position: 'relative',
  },
  actionIconContainerActive: {
    // No background change when active - only icon fill changes
  },
  filterBadge: {
    position: 'absolute',
    top: -sp(2),
    right: -sp(2),
    minWidth: sp(18),
    height: sp(18),
    borderRadius: sp(9),
    backgroundColor: '#212121',
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: sp(4),
  },
  filterBadgeText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(10),
    color: '#FFFFFF',
    lineHeight: fp(12),
  },
  actionLabel: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(12),
    color: '#212121',
    textAlign: 'center',
    letterSpacing: 0.06,
    lineHeight: fp(20),
  },
  section: {
    paddingHorizontal: wp(16),
    paddingVertical: hp(24),
  },
  sectionTitle: {
    fontFamily: 'HankenGrotesk_700Bold',
    fontSize: fp(24),
    color: '#0F0D2D',
    marginBottom: hp(16),
    letterSpacing: 0.12,
    lineHeight: fp(32),
  },
  marketStats: {
    flexDirection: 'row',
    gap: wp(10),
  },
  statBox: {
    flex: 1,
    borderWidth: 1,
    borderColor: 'rgba(33, 33, 33, 0.05)',
    borderRadius: sp(12),
    paddingHorizontal: wp(16),
    paddingVertical: hp(12),
  },
  statValue: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(17),
    color: '#212121',
    lineHeight: fp(22),  // 17 * 1.3
  },
  statLabel: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(12),
    color: '#212121',
    opacity: 0.4,
    marginTop: hp(2),
    lineHeight: fp(16),  // 12 * 1.3
  },
  priceTooltip: {
    alignSelf: 'flex-end',
    flexDirection: 'row',
    backgroundColor: '#F4F4F4',
    borderRadius: sp(16),
    paddingHorizontal: wp(12),
    paddingVertical: hp(6),
    gap: wp(8),
    marginTop: hp(16),
    marginRight: wp(8),
  },
  tooltipPrice: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(15),
    color: '#212121',
  },
  tooltipDate: {
    fontFamily: 'HankenGrotesk_400Regular',
    fontSize: fp(15),
    color: '#212121',
  },
  chartContainer: {
    marginTop: hp(8),
    marginHorizontal: wp(-16),
  },
  periodSelector: {
    flexDirection: 'row',
    backgroundColor: '#FAFAFA',
    borderRadius: sp(112),
    padding: sp(2),
    marginTop: hp(16),
  },
  periodButton: {
    flex: 1,
    paddingHorizontal: wp(12),
    paddingVertical: hp(6),
    borderRadius: sp(16),
    alignItems: 'center',
  },
  periodButtonActive: {
    backgroundColor: 'rgba(33, 33, 33, 0.05)',
  },
  periodText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(15),
    color: '#212121',
    letterSpacing: 0.075,
    lineHeight: fp(20),
  },
  periodTextActive: {
    color: '#212121',
  },
  tabSelector: {
    flexDirection: 'row',
    backgroundColor: 'rgba(118, 118, 128, 0.12)',
    borderRadius: sp(100),
    padding: sp(4),
    marginBottom: hp(16),
  },
  tab: {
    flex: 1,
    paddingVertical: hp(8),
    borderRadius: sp(96),
    alignItems: 'center',
  },
  tabActive: {
    backgroundColor: '#FFFFFF',
    shadowColor: '#000',
    shadowOffset: { width: 0, height: hp(2) },
    shadowOpacity: 0.06,
    shadowRadius: sp(20),
    elevation: 2,
  },
  tabText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(14),
    color: '#000000',
  },
  tabTextActive: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontWeight: '600',
  },
  orderBookTable: {
    backgroundColor: '#FFFFFF',
    borderRadius: sp(16),
    overflow: 'hidden',
  },
  tableHeader: {
    flexDirection: 'row',
    borderBottomWidth: 1,
    borderBottomColor: 'rgba(33, 33, 33, 0.05)',
  },
  tableHeaderCell: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(13),
    color: '#212121',
    paddingVertical: hp(8),
    paddingHorizontal: wp(8),
    letterSpacing: 0.075,
    lineHeight: fp(18),
  },
  tableRow: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  tableRowAlt: {
    backgroundColor: '#F2F2F4',
  },
  tableCell: {
    paddingVertical: hp(8),
    paddingHorizontal: wp(8),
  },
  tableCellText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(13),
    color: '#212121',
    letterSpacing: -0.26,
  },
  tableCellTextBold: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(13),
    color: '#212121',
    letterSpacing: -0.26,
  },
  orderBookEmptyState: {
    paddingVertical: hp(32),
    paddingHorizontal: wp(16),
    alignItems: 'center',
    backgroundColor: '#FBFBFB',
  },
  orderBookEmptyText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(14),
    color: '#8E8E93',
    textAlign: 'center',
  },
  seeOrderBookButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: wp(8),
    borderWidth: 1,
    borderColor: '#212121',
    borderRadius: sp(12),
    paddingVertical: hp(14),
    paddingHorizontal: wp(20),
    marginTop: hp(24),
  },
  seeOrderBookText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(16),
    color: '#212121',
    letterSpacing: 0.08,
    lineHeight: fp(20),
  },
  bottomBar: {
    position: 'absolute',
    bottom: 0,
    left: 0,
    right: 0,
    paddingTop: hp(30),
    paddingBottom: hp(25),
    paddingHorizontal: wp(16),
  },
  bottomBarContent: {
    flexDirection: 'row',
    alignItems: 'center',
    marginRight: wp(54),
  },
  orderButtons: {
    flexDirection: 'row',
    alignItems: 'center',
    flex: 1,
  },
  buyButton: {
    backgroundColor: '#54B368',
    borderTopLeftRadius: sp(64),
    borderBottomLeftRadius: sp(64),
    borderTopRightRadius: sp(3),
    borderBottomRightRadius: sp(3),
    height: sp(48),
    flex: 1,
    paddingHorizontal: wp(16),
    paddingVertical: hp(14),
    alignItems: 'center',
    justifyContent: 'center',
  },
  sellButton: {
    backgroundColor: '#D35741',
    borderTopLeftRadius: sp(3),
    borderBottomLeftRadius: sp(3),
    borderTopRightRadius: sp(64),
    borderBottomRightRadius: sp(64),
    height: sp(48),
    flex: 1,
    marginLeft: wp(4),
    paddingHorizontal: wp(16),
    paddingVertical: hp(14),
    alignItems: 'center',
    justifyContent: 'center',
  },
  orderButtonText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(13),
    color: '#FFFFFF',
    letterSpacing: 0.065,
    lineHeight: fp(18),
    textAlign: 'center',
  },
  aiButtonOuter: {
    position: 'absolute',
    right: wp(16),
    bottom: hp(25),
    width: sp(42),
    height: sp(42),
    borderRadius: sp(230),
    backgroundColor: '#F7F7F7',
    borderWidth: 0.78,
    borderColor: '#EFEFEF',
    justifyContent: 'center',
    alignItems: 'center',
  },
  aiButtonInner: {
    width: sp(42),
    height: sp(42),
    borderRadius: sp(230),
    justifyContent: 'center',
    alignItems: 'center',
  },
  // Make an Offer Modal Styles
  offerModalContent: {
    paddingTop: hp(16),
  },
  offerModalHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: wp(16),
    paddingBottom: hp(16),
    borderBottomWidth: 1,
    borderBottomColor: '#F0F0F0',
    position: 'relative',
  },
  offerModalTitle: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(17),
    color: '#212121',
  },
  offerModalCloseButton: {
    position: 'absolute',
    right: wp(16),
    width: sp(32),
    height: sp(32),
    borderRadius: sp(16),
    backgroundColor: '#F5F5F5',
    justifyContent: 'center',
    alignItems: 'center',
  },
  offerWatchInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: wp(16),
    paddingVertical: hp(16),
    borderBottomWidth: 1,
    borderBottomColor: '#F0F0F0',
  },
  offerWatchImageContainer: {
    width: sp(60),
    height: sp(60),
    borderRadius: sp(8),
    backgroundColor: '#F8F8F8',
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: wp(12),
    overflow: 'hidden',
  },
  offerWatchImage: {
    width: sp(50),
    height: sp(50),
    resizeMode: 'contain',
  },
  offerWatchDetails: {
    flex: 1,
  },
  offerWatchName: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(16),
    color: '#212121',
    marginBottom: hp(4),
  },
  offerWatchPrice: {
    fontFamily: 'HankenGrotesk_400Regular',
    fontSize: fp(14),
    color: '#8E8E93',
  },
  offerInputSection: {
    paddingHorizontal: wp(16),
    paddingTop: hp(24),
    paddingBottom: hp(16),
  },
  offerInputLabel: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(15),
    color: '#212121',
    marginBottom: hp(12),
  },
  offerInputContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderColor: '#E5E5E5',
    borderRadius: sp(12),
    paddingHorizontal: wp(16),
    paddingVertical: hp(14),
  },
  offerInputCurrency: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(18),
    color: '#8E8E93',
    marginRight: wp(8),
  },
  offerInput: {
    flex: 1,
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(18),
    color: '#212121',
    padding: 0,
  },
  offerSubmitButton: {
    marginHorizontal: wp(16),
    paddingVertical: hp(16),
    borderRadius: sp(99),
    backgroundColor: '#212121',
    alignItems: 'center',
    marginTop: hp(8),
  },
  offerSubmitButtonDisabled: {
    opacity: 0.5,
  },
  offerSubmitButtonText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(16),
    color: '#FFFFFF',
  },
  offerSubmittedContainer: {
    alignItems: 'center',
    paddingVertical: hp(40),
    paddingHorizontal: wp(16),
  },
  offerSubmittedIconContainer: {
    width: sp(64),
    height: sp(64),
    borderRadius: sp(32),
    backgroundColor: '#E8F4FD',
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: hp(20),
  },
  offerSubmittedText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(16),
    color: '#8E8E93',
    marginBottom: hp(8),
  },
  offerSubmittedAmount: {
    fontFamily: 'HankenGrotesk_700Bold',
    fontSize: fp(32),
    color: '#212121',
  },
  // V2-Off Filters
  v2OffFiltersSection: {
    paddingHorizontal: wp(16),
    paddingTop: hp(20),
    paddingBottom: hp(8),
  },
  v2OffFiltersTitle: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(18),
    color: '#212121',
    letterSpacing: 0.09,
    lineHeight: fp(22),
    marginBottom: hp(12),
  },
  v2OffFiltersRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: wp(10),
  },
  v2OffFilterButton: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: wp(16),
    paddingVertical: hp(10),
    borderRadius: sp(99),
    borderWidth: 1,
    borderColor: '#E0E0E0',
    backgroundColor: '#FFFFFF',
    gap: wp(6),
  },
  v2OffFilterButtonActive: {
    borderColor: '#212121',
    backgroundColor: '#F5F5F5',
  },
  v2OffFilterButtonText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(14),
    color: '#212121',
    letterSpacing: 0.07,
  },
  v2OffFilterButtonTextActive: {
    color: '#212121',
    fontFamily: 'HankenGrotesk_600SemiBold',
  },
  // Filter Modals
  filterModalContent: {
    paddingTop: hp(12),
  },
  filterModalHandle: {
    width: sp(36),
    height: sp(4),
    borderRadius: sp(2),
    backgroundColor: '#E0E0E0',
    alignSelf: 'center',
    marginBottom: hp(16),
  },
  filterModalTitle: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(18),
    color: '#212121',
    paddingHorizontal: wp(20),
    marginBottom: hp(16),
  },
  filterModalScroll: {
    paddingHorizontal: wp(20),
  },
  filterModalOption: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: hp(14),
    borderBottomWidth: 1,
    borderBottomColor: '#F5F5F5',
    gap: wp(12),
  },
  filterModalOptionIcon: {
    fontSize: fp(20),
    width: sp(24),
    textAlign: 'center',
  },
  filterModalOptionText: {
    flex: 1,
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(15),
    color: '#666666',
    letterSpacing: 0.075,
  },
  filterModalOptionTextActive: {
    color: '#212121',
    fontFamily: 'HankenGrotesk_600SemiBold',
  },
  filterModalCheckmark: {
    width: sp(24),
    height: sp(24),
    justifyContent: 'center',
    alignItems: 'center',
  },
  // Year Filter
  yearFilterColumns: {
    flexDirection: 'row',
    paddingHorizontal: wp(20),
    gap: wp(16),
    height: hp(280),
  },
  yearFilterColumn: {
    flex: 1,
  },
  yearFilterColumnHeader: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(14),
    color: '#8E8E93',
    textAlign: 'center',
    paddingBottom: hp(10),
    borderBottomWidth: 1,
    borderBottomColor: '#F0F0F0',
    marginBottom: hp(4),
  },
  yearFilterScroll: {
    flex: 1,
  },
  yearFilterItem: {
    paddingVertical: hp(10),
    paddingHorizontal: wp(12),
    borderRadius: sp(10),
    alignItems: 'center',
  },
  yearFilterItemActive: {
    backgroundColor: '#F0F0F0',
  },
  yearFilterItemText: {
    fontFamily: 'HankenGrotesk_500Medium',
    fontSize: fp(15),
    color: '#666666',
  },
  yearFilterItemTextActive: {
    color: '#212121',
    fontFamily: 'HankenGrotesk_600SemiBold',
  },
  yearFilterApplyButton: {
    marginHorizontal: wp(20),
    marginTop: hp(16),
    paddingVertical: hp(14),
    borderRadius: sp(99),
    backgroundColor: '#212121',
    alignItems: 'center',
  },
  yearFilterApplyText: {
    fontFamily: 'HankenGrotesk_600SemiBold',
    fontSize: fp(16),
    color: '#FFFFFF',
  },
});

/** M5: grey placeholder rows in the shape of the listing table rows. */
const ROW_PAGE = 30;

function OrderRowsSkeleton() {
  return (
    <View>
      {Array.from({ length: 5 }).map((_, i) => (
        <View key={i} style={[styles.tableRow, i % 2 === 0 && styles.tableRowAlt]}>
          {[0.5, 0.6, 0.7, 0.35].map((w, c) => (
            <View key={c} style={[styles.tableCell, { flex: 1, alignItems: 'center' }]}>
              <Shimmer style={{ width: `${w * 100}%`, height: hp(12) }} />
              {c < 2 ? <Shimmer style={{ width: `${w * 60}%`, height: hp(9), marginTop: hp(5) }} /> : null}
            </View>
          ))}
        </View>
      ))}
    </View>
  );
}
