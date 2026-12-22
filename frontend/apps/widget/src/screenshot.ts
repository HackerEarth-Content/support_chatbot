// A screenshot goes to the API as base64. The server re-encodes it (≤1568px, metadata dropped)
// and refuses over 5 MB, so large or huge images are scaled down here first: faster upload, and
// a phone photo of a screen still fits.

export const MAX_BYTES = 5_000_000;
export const MAX_SIDE = 1568;
export const ACCEPTED = ["image/png", "image/jpeg", "image/webp"];

export class ScreenshotError extends Error {}

export type PreparedScreenshot = { base64: string; previewUrl: string; name: string };

function toBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(new ScreenshotError("Couldn't read that image. Try another file."));
    reader.readAsDataURL(blob);
  });
}

export function scaledSize(width: number, height: number, maxSide = MAX_SIDE): [number, number] {
  const scale = Math.min(1, maxSide / Math.max(width, height));
  return [Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale))];
}

async function downscale(file: Blob): Promise<Blob> {
  const bitmap = await createImageBitmap(file);
  try {
    const [width, height] = scaledSize(bitmap.width, bitmap.height);
    const canvas = new OffscreenCanvas(width, height);
    const context = canvas.getContext("2d");
    if (!context) throw new ScreenshotError("Couldn't prepare that image. Try another file.");
    context.drawImage(bitmap, 0, 0, width, height);
    return await canvas.convertToBlob({ type: "image/webp", quality: 0.9 });
  } finally {
    bitmap.close();
  }
}

export async function prepareScreenshot(file: File): Promise<PreparedScreenshot> {
  if (!ACCEPTED.includes(file.type)) {
    throw new ScreenshotError("Attach a PNG, JPEG or WebP image.");
  }
  let blob: Blob = file;
  if (file.size > MAX_BYTES / 2 || (await isLarge(file))) {
    blob = await downscale(file);
  }
  if (blob.size > MAX_BYTES) throw new ScreenshotError("That image is over 5 MB. Try a smaller one.");
  return { base64: await toBase64(blob), previewUrl: URL.createObjectURL(blob), name: file.name || "Screenshot" };
}

async function isLarge(file: Blob): Promise<boolean> {
  try {
    const bitmap = await createImageBitmap(file);
    const large = Math.max(bitmap.width, bitmap.height) > MAX_SIDE;
    bitmap.close();
    return large;
  } catch {
    throw new ScreenshotError("Couldn't open that image. Try another file.");
  }
}
