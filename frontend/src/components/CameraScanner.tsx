import { useEffect, useRef, useState } from "react";
import { BrowserMultiFormatReader, type IScannerControls } from "@zxing/browser";
import { X } from "lucide-react";

/** Full-screen camera view that reads a barcode or QR code and returns its text once.
 * Needs HTTPS (or localhost) and the person's permission to use the camera. */
export function CameraScanner({ onCode, onClose }: { onCode: (code: string) => void; onClose: () => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState("");
  const latest = useRef(onCode);  // the camera starts once; always report to the newest callback
  latest.current = onCode;
  useEffect(() => {
    let controls: IScannerControls | undefined;
    let done = false;
    const reader = new BrowserMultiFormatReader();
    reader.decodeFromConstraints({ video: { facingMode: { ideal: "environment" } } }, video.current!, (result, _err, c) => {
      controls = c;
      if (result && !done) {
        done = true;
        navigator.vibrate?.(60);
        c.stop();
        latest.current(result.getText());
      }
    }).then((c) => { controls = c; }).catch((e: Error) => {
      setError(/permission|NotAllowed/i.test(e.name + e.message)
        ? "Camera access was blocked. Allow the camera for this site in your browser settings, or type the code instead."
        : "No camera found, or it's in use by another app. You can type the code instead.");
    });
    return () => { done = true; controls?.stop(); };
  }, []);
  return (
    <div className="camera-scan" role="dialog" aria-modal="true" aria-label="Scan with camera">
      <video ref={video} playsInline muted />
      <div className="camera-frame" aria-hidden="true" />
      <div className="camera-bar">
        <span>{error || "Point the camera at a bin or product barcode"}</span>
        <button className="btn" onClick={onClose}><X />Close</button>
      </div>
    </div>
  );
}
