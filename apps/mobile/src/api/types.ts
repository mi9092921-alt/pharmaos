/** Response shapes of the eleven mobile read routes (plan Rev 5.9 §6.2). */

export type Money = string; // Decimal as the API serialises it — never a float

export interface DashboardCard {
  key: string;
  title_key: string;
  value: string | number;
  unit: 'EGP' | 'count';
  comparison?: { previous: string; period: string };
}
export interface Dashboard {
  cards: DashboardCard[];
  generated_at: string;
}

export interface Overview {
  alerts_open: number;
  expiring_soon: number;
  low_stock: number;
  shortages_open: number;
}

export interface AlertItem {
  id: string;
  rule_key: string;
  severity: 'critical' | 'warning' | 'info';
  entity_type: string | null;
  first_seen: string | null;
  last_seen: string | null;
  message_key: string;
  status: 'active' | 'acknowledged' | 'resolved';
  params_redacted: Record<string, unknown>;
}

export interface ExpiryItem {
  batch_id: string;
  medication_name: string;
  expiry_date: string;
  days_left: number;
  quantity: string;
  bucket: 'expired' | 'critical' | 'warning';
}

export interface InventoryItem {
  medication_id: string;
  name: string;
  on_hand: string;
  reorder_point: string | null;
  is_low_stock: boolean;
  status: 'low' | 'out' | 'ok';
  valuation?: Money; // only when the server's financial redaction allows it
}

export interface ShortageItem {
  shortage_id: string;
  medication_name: string;
  severity: string;
  created_at: string | null;
  substitutes_count: number;
}

export interface Substitute {
  medication_id: string;
  name: string;
  stock: string;
  price: Money | null;
}

export interface NotificationItem {
  id: string;
  title_key: string;
  body_key: string;
  priority: string;
  created_at: string | null;
  read_at: string | null;
  params_redacted: Record<string, unknown>;
}

export interface BarcodeCard {
  identity: { medication_id: string; trade_name: string; trade_name_ar: string | null };
  names: { trade_name: string; trade_name_ar: string | null };
  packaging: { level: number; name_ar: string; selling_price?: Money }[];
  selling_price: Money | null;
  requires_prescription: boolean;
  controlled_substance: boolean;
  shelf_location: string | null;
  sellable_stock: string;
  nearest_expiry: string | null;
  expiring_batches_count: number;
  is_low_stock: boolean;
  expired_line: boolean;
}

export interface Page<T> {
  items: T[];
  has_more: boolean;
}

export interface BranchChoice {
  branch_id: string;
  name: string;
}
