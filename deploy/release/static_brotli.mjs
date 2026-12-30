/** Verify a bounded binary batch from web_readiness; no paths or environment inputs. */
import { readSync } from 'node:fs'
import { brotliDecompressSync } from 'node:zlib'

function readExactly(size, allowEof = false) {
  const data = Buffer.alloc(size)
  let offset = 0
  while (offset < size) {
    const read = readSync(0, data, offset, size - offset)
    if (!read) {
      if (allowEof && offset === 0) return null
      throw new Error('incomplete_batch')
    }
    offset += read
  }
  return data
}

try {
  let total = 0
  let count = 0
  for (;;) {
    const header = readExactly(8, true)
    if (header === null) break
    const encodedSize = header.readUInt32BE(0)
    const originalSize = header.readUInt32BE(4)
    total += encodedSize + originalSize
    if (++count > 10000 || !encodedSize || encodedSize > 64 * 1024 * 1024
        || originalSize > 64 * 1024 * 1024 || total > 512 * 1024 * 1024) {
      throw new Error('oversized_batch')
    }
    const encoded = readExactly(encodedSize)
    const original = readExactly(originalSize)
    const result = brotliDecompressSync(encoded, {
      info: true, maxOutputLength: Math.max(1, originalSize),
    })
    // Brotli accepts a valid prefix by default; every input byte must be consumed.
    if (result.engine.bytesWritten !== encodedSize || !result.buffer.equals(original)) {
      throw new Error('invalid_companion')
    }
  }
  if (!count) throw new Error('empty_batch')
} catch {
  // The parent exposes only the fixed refusal code, never codec/input details.
  process.exitCode = 1
}
