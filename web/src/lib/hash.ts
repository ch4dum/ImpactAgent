import { createSHA256 } from "hash-wasm";

const CHUNK = 8 * 1024 * 1024;

/**
 * SHA-256 of a file, streamed in chunks (a demo can be several hundred MB; hashing the whole
 * buffer at once would double the memory). `onProgress` receives 0…1.
 */
export async function hashFile(file: File, onProgress?: (fraction: number) => void): Promise<string> {
  const hasher = await createSHA256();
  hasher.init();
  for (let offset = 0; offset < file.size; offset += CHUNK) {
    const slice = file.slice(offset, Math.min(offset + CHUNK, file.size));
    hasher.update(new Uint8Array(await slice.arrayBuffer()));
    onProgress?.(Math.min(1, (offset + CHUNK) / Math.max(file.size, 1)));
  }
  onProgress?.(1);
  return hasher.digest("hex");
}

/** PUT the file to the presigned R2 URL with upload progress (fetch has no upload progress). */
export function putToPresigned(
  url: string,
  file: File,
  headers: Record<string, string> = {},
  onProgress?: (fraction: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", url, true);
    // the API already signs `Content-Type` (repo.py returns it in `headers`): set every header
    // exactly once, otherwise XHR combines duplicates into "a, a" and R2 rejects the signature
    const sent = new Map<string, string>();
    for (const [key, value] of Object.entries(headers ?? {})) {
      sent.set(key.toLowerCase(), value);
    }
    if (!sent.has("content-type")) sent.set("content-type", "application/octet-stream");
    for (const [key, value] of sent) request.setRequestHeader(key, value);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded / event.total);
    };
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) resolve();
      else reject(new Error(`upload failed (${request.status})`));
    };
    request.onerror = () => reject(new Error("upload failed (network / CORS)"));
    request.send(file);
  });
}
