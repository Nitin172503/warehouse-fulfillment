import { useEffect, useRef } from "react";
import JsBarcode from "jsbarcode";

/** A Code 128 barcode as crisp SVG (prints sharply at any size). */
export function Barcode({ value, height = 44, width = 1.6, label = true }: { value: string; height?: number; width?: number; label?: boolean }) {
  const ref = useRef<SVGSVGElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    try {
      JsBarcode(ref.current, value, { format: "CODE128", height, width, displayValue: label, fontSize: 12, margin: 0,
        font: "Montserrat, sans-serif", textMargin: 2, background: "transparent", lineColor: "#0a0a0b" });
    } catch { /* invalid characters: leave empty */ }
  }, [value, height, width, label]);
  return <svg ref={ref} role="img" aria-label={`Barcode ${value}`} />;
}
