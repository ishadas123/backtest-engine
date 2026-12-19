const nf = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const nf0 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** Display only: the stored values stay exact decimal strings in the result file. */
export function money(s: string | number | null | undefined): string {
  if (s === null || s === undefined || s === "") return "–";
  const n = Number(s);
  return Number.isFinite(n) ? nf.format(n) : String(s);
}
export function money0(n: number): string {
  return nf0.format(n);
}
export function pct(s: string | null | undefined): string {
  return s === null || s === undefined ? "–" : `${nf.format(Number(s))}%`;
}
export function monthLabel(ym: string): string {
  const [y, m] = ym.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleString("en-GB", { month: "short", year: "2-digit", timeZone: "UTC" });
}
export function dateLabel(iso: string | null): string {
  if (!iso) return "–";
  const d = new Date(iso.length === 10 ? iso + "T00:00:00Z" : iso);
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: "UTC" });
}
export const tone = (s: string | null | undefined): "pos" | "neg" | "" =>
  s === null || s === undefined ? "" : Number(s) > 0 ? "pos" : Number(s) < 0 ? "neg" : "";
