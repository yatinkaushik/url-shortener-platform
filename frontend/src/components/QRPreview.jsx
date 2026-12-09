import React, { useEffect, useState } from "react";
import { Download, QrCode } from "lucide-react";
import { generateQrAssets } from "../utils/qrGenerator";
import { triggerTextDownload } from "../utils/exportHistory";
import { Button } from "./ui";

export default function QRPreview({ shortUrl, shortCode, large = false }) {
  const [qrState, setQrState] = useState({ pngDataUrl: null, svgString: null, error: null });

  useEffect(() => {
    let cancelled = false;

    generateQrAssets(shortUrl)
      .then(({ pngDataUrl, svgString }) => {
        if (!cancelled) {
          setQrState({ pngDataUrl, svgString, error: null });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setQrState({
            pngDataUrl: null,
            svgString: null,
            error: "QR preview unavailable; your short link still works normally.",
          });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [shortUrl]);

  const isLocalhostUrl = /^https?:\/\/(localhost|127\.0\.0\.1)(:|\/|$)/i.test(shortUrl);

  const handleDownloadSvg = () => {
    if (!qrState.svgString) return;
    triggerTextDownload(qrState.svgString, "image/svg+xml;charset=utf-8", `${shortCode}-qr.svg`);
  };

  const sizePx = large ? 220 : 160;

  return (
    <div className="qr-section">
      <div className="qr-header">
        <QrCode size={15} className="inline-icon" aria-hidden="true" />
        <span>QR Code</span>
      </div>

      {qrState.error && (
        <div className="qr-fallback" role="status">
          {qrState.error}
        </div>
      )}

      {qrState.pngDataUrl && (
        <div className={`qr-content ${large ? "qr-content-large" : ""}`}>
          <div className="qr-image-frame">
            <img
              src={qrState.pngDataUrl}
              alt={`QR code for ${shortCode}`}
              className="qr-image"
              width={sizePx}
              height={sizePx}
            />
          </div>
          <div className="qr-actions">
            <a
              href={qrState.pngDataUrl}
              download={`${shortCode}-qr.png`}
              className="ui-btn ui-btn-sm action-btn"
            >
              <Download size={15} aria-hidden="true" />
              Download PNG
            </a>
            {qrState.svgString && (
              <Button size="sm" className="action-btn" onClick={handleDownloadSvg}>
                <Download size={15} aria-hidden="true" />
                Download SVG
              </Button>
            )}
            {isLocalhostUrl && (
              <p className="ui-hint">
                Note: localhost short URLs only open on devices that can reach this host address.
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
