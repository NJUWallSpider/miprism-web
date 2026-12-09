import type { Gap, SearchParams } from "./types";

export const unknown = "—";
export const number = (value: number | null | undefined) =>
  value == null ? unknown : new Intl.NumberFormat("en", { maximumFractionDigits: 0 }).format(value);
export const decimal = (value: number | null | undefined) =>
  value == null ? unknown : value.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const gib = (value: number | null | undefined) =>
  value == null ? unknown : decimal(value / 2 ** 30);
export const shortDate = (value: string | null | undefined) => value ? value.slice(5, 10) : unknown;
export const day = (value: string | null | undefined) => value ? value.slice(0, 10) : unknown;
export const solver = (value: string) => ({highs: "HiGHS", scip: "SCIP"}[value] || value);
export const human = (value: string) => value.replaceAll("_", " ");
export const cpuLabel = (value: string) => value.replace(/\(R\)|\(TM\)/gi, "").replace(/\s+CPU\s+@.*$/i, "");
export const gap = (value: Gap) => value.kind === "finite"
  ? new Intl.NumberFormat("en", { style: "percent", maximumSignificantDigits: 4 }).format(value.value)
  : value.kind === "pos_inf" ? "∞" : unknown;
export function search(parameters: SearchParams) {
  const result = new URLSearchParams();
  Object.entries(parameters).forEach(([key, value]) => {
    if (typeof value === "string" && value) result.set(key, value);
  });
  return result;
}
export function pageNumber(value: string | string[] | undefined) {
  const page = Number(value);
  return Number.isInteger(page) && page > 0 && page <= 10000 ? page : 1;
}
export function display(value: unknown): string {
  if (value == null) return unknown;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en", {maximumSignificantDigits: 8});
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
