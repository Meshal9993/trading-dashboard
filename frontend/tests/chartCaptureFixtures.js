// Constructed capture fixtures used only by frontend tests.
import { deflateSync } from 'node:zlib'
import { pngCrc32 } from '../src/services/chartCapture'

export function frozenSnapshot() {
  const timestamp = '2026-11-09T15:04:00Z'
  const candle = { timestamp, open: 19, high: 19, low: 19, close: 19, volume: null }
  return { snapshot_id: 'ds_' + 'a'.repeat(64), symbol: 'AAPL', timeframe: '1m',
    as_of: '2026-11-09T15:05:10+00:00', candle, candles: [candle],
    metadata: [{ timestamp, interval_end: '2026-11-09T15:05:00Z', is_complete: true }],
    sma: { short_period: 2, long_period: 3, short: 16, long: 13, crossover: 'up' },
    sma_points: [{ timestamp, short: 16, long: 13, crossover: 'up' }] }
}
export function frozenProps(snapshot = frozenSnapshot()) {
  return { mode: 'snapshot', timeframe: snapshot.timeframe,
    observations: snapshot.candles.map(candle => ({ ...candle, event_time: candle.timestamp, is_complete: true })),
    sma: { short_period: snapshot.sma.short_period, long_period: snapshot.sma.long_period, points: snapshot.sma_points } }
}
function chunk(type, bytes) {
  const result = Buffer.alloc(12 + bytes.length)
  result.writeUInt32BE(bytes.length)
  result.write(type, 4)
  bytes.copy(result, 8)
  result.writeUInt32BE(pngCrc32(result.subarray(4, result.length - 4)), result.length - 4)
  return result
}
export function validPng() {
  const header = Buffer.alloc(13)
  header.writeUInt32BE(1, 0); header.writeUInt32BE(1, 4); header[8] = 8; header[9] = 6
  return 'data:image/png;base64,' + Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', header),
    chunk('IDAT', deflateSync(Buffer.from([0, 46, 196, 160, 255]))), chunk('IEND', Buffer.alloc(0)),
  ]).toString('base64')
}
export function pngChunks(dataUrl) {
  const bytes = Buffer.from(dataUrl.split(',')[1], 'base64')
  const chunks = []
  for (let offset = 8; offset < bytes.length;) {
    const length = bytes.readUInt32BE(offset)
    const end = offset + length + 12
    chunks.push({ type: bytes.toString('ascii', offset + 4, offset + 8),
      payload: bytes.subarray(offset + 8, end - 4), crc: bytes.readUInt32BE(end - 4),
      actualCrc: pngCrc32(bytes.subarray(offset + 4, end - 4)) })
    offset = end
  }
  return chunks
}
