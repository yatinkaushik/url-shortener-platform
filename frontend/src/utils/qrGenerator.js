const UNSAFE_SVG_PATTERN = /<script\b|on[a-z]+\s*=|javascript:|<foreignObject\b/i;

export async function generateQrAssets(shortUrl) {
  const { default: QRCode } = await import("qrcode");
  const options = {
    errorCorrectionLevel: "M",
    margin: 4,
    width: 200,
    color: {
      dark: "#0f172a",
      light: "#ffffff",
    },
  };

  const pngDataUrl = await QRCode.toDataURL(shortUrl, options);
  const svgString = await QRCode.toString(shortUrl, {
    ...options,
    type: "svg",
  });

  if (
    typeof svgString !== "string" ||
    !svgString.trim().startsWith("<svg") ||
    UNSAFE_SVG_PATTERN.test(svgString)
  ) {
    throw new Error("Generated SVG failed safety validation.");
  }

  return { pngDataUrl, svgString };
}
