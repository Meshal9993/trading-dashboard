// Capture the actual chart canvas only after its frozen data has been matched.
const PNG_SIGNATURE = [137, 80, 78, 71, 13, 10, 26, 10]
export const SNAPSHOT_PNG_KEYWORD = 'TradingDashboardSnapshot'
const FIELDS = ['open', 'high', 'low', 'close', 'volume']
const MAX_PNG_BYTES = 2 * 1024 * 1024
const encoder = new TextEncoder()

export function snapshotCaptureMetadata(snapshot) {
  if (!snapshot || !/^ds_[0-9a-f]{64}$/.test(snapshot.snapshot_id) || snapshot.symbol !== 'AAPL' ||
      !['1m', '5m', '15m', '1h', '1d'].includes(snapshot.timeframe) ||
      !Number.isFinite(Date.parse(snapshot.as_of)) || !Number.isFinite(Date.parse(snapshot.candle?.timestamp))) {
    throw new Error('Load a valid frozen decision snapshot before capturing the chart.')
  }
  return { snapshot_id: snapshot.snapshot_id, symbol: snapshot.symbol, timeframe: snapshot.timeframe,
    as_of: snapshot.as_of, candle_timestamp: snapshot.candle.timestamp }
}

export function assertFrozenChartMatch(snapshot, { mode, timeframe, observations, sma }) {
  snapshotCaptureMetadata(snapshot)
  const candles = snapshot.candles
  if (mode !== 'snapshot' || timeframe !== snapshot.timeframe || !Array.isArray(candles) || !candles.length ||
      !Array.isArray(observations) || observations.length !== candles.length ||
      !Array.isArray(snapshot.metadata) || snapshot.metadata.length !== candles.length) {
    throw new Error('Chart does not match the frozen snapshot. Reload the snapshot and recapture.')
  }
  let lastTime = -Infinity
  for (const [index, candle] of candles.entries()) {
    const observed = observations[index]
    const state = snapshot.metadata[index]
    const candleTime = Date.parse(candle.timestamp)
    if (!Number.isFinite(candleTime) || candleTime <= lastTime || candleTime > Date.parse(snapshot.as_of) ||
        state.timestamp !== candle.timestamp || state.is_complete !== true ||
        !Number.isFinite(Date.parse(state.interval_end)) || Date.parse(state.interval_end) > Date.parse(snapshot.as_of) ||
        observed?.event_time !== candle.timestamp || observed.is_complete !== true ||
        !FIELDS.every(key => observed[key] === candle[key]) ||
        !['open', 'high', 'low', 'close'].every(key => Number.isFinite(candle[key]) && candle[key] > 0) ||
        !(candle.volume === null || (Number.isSafeInteger(candle.volume) && candle.volume >= 0))) {
      throw new Error('Chart contains changed, forming or future candle data. Recapture the frozen snapshot.')
    }
    lastTime = candleTime
  }
  const latest = candles.at(-1)
  if (latest.timestamp !== snapshot.candle.timestamp || !FIELDS.every(key => latest[key] === snapshot.candle[key])) {
    throw new Error('Selected candle does not match the frozen chart cutoff.')
  }
  const points = snapshot.sma_points
  if (!sma || sma.short_period !== snapshot.sma?.short_period || sma.long_period !== snapshot.sma?.long_period ||
      !Array.isArray(points) || points.length !== candles.length || !Array.isArray(sma.points) || sma.points.length !== points.length ||
      !points.every((point, index) => point.timestamp === candles[index].timestamp &&
        ['timestamp', 'short', 'long', 'crossover'].every(key => sma.points[index]?.[key] === point[key]) &&
        ['short', 'long'].every(key => point[key] === null || (Number.isFinite(point[key]) && point[key] > 0)) &&
        [null, 'up', 'down'].includes(point.crossover))) {
    throw new Error('Chart SMA values do not match the frozen Python calculations. Reload and recapture.')
  }
}

const crcTable = Array.from({ length: 256 }, (_, value) => {
  for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1
  return value >>> 0
})
export function pngCrc32(bytes) {
  let crc = 0xffffffff
  for (const byte of bytes) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}
function pngChunk(type, data) {
  const chunk = new Uint8Array(12 + data.length)
  const view = new DataView(chunk.buffer)
  view.setUint32(0, data.length)
  chunk.set(encoder.encode(type), 4)
  chunk.set(data, 8)
  view.setUint32(chunk.length - 4, pngCrc32(chunk.subarray(4, chunk.length - 4)))
  return chunk
}
function dataUrlBytes(dataUrl) {
  if (typeof dataUrl !== 'string' || !dataUrl.startsWith('data:image/png;base64,') || dataUrl.length > MAX_PNG_BYTES * 1.4) {
    throw new Error('Chart export must be a PNG under 2 MiB.')
  }
  let binary
  try { binary = atob(dataUrl.slice('data:image/png;base64,'.length)) } catch { throw new Error('Chart PNG is unreadable.') }
  const bytes = Uint8Array.from(binary, char => char.charCodeAt(0))
  if (bytes.length > MAX_PNG_BYTES || !PNG_SIGNATURE.every((byte, index) => bytes[index] === byte)) throw new Error('Chart PNG is unreadable.')
  return bytes
}
function toDataUrl(bytes) {
  const parts = []
  for (let index = 0; index < bytes.length; index += 8192) parts.push(String.fromCharCode(...bytes.subarray(index, index + 8192)))
  return 'data:image/png;base64,' + btoa(parts.join(''))
}

export function embedSnapshotMetadata(dataUrl, metadata) {
  const bytes = dataUrlBytes(dataUrl)
  const chunks = [bytes.subarray(0, 8)]
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  let offset = 8, ended = false
  while (offset + 12 <= bytes.length) {
    const length = view.getUint32(offset)
    const end = offset + 12 + length
    if (end > bytes.length) throw new Error('Chart PNG has a truncated chunk.')
    const type = String.fromCharCode(...bytes.subarray(offset + 4, offset + 8))
    if (view.getUint32(end - 4) !== pngCrc32(bytes.subarray(offset + 4, end - 4))) throw new Error('Chart PNG checksum failed.')
    const payload = bytes.subarray(offset + 8, end - 4)
    const isPreviousSnapshot = type === 'tEXt' && String.fromCharCode(...payload.subarray(0, SNAPSHOT_PNG_KEYWORD.length + 1)) === SNAPSHOT_PNG_KEYWORD + '\0'
    if (type === 'IEND') {
      if (length || end !== bytes.length) throw new Error('Chart PNG has an invalid ending.')
      chunks.push(pngChunk('tEXt', encoder.encode(SNAPSHOT_PNG_KEYWORD + '\0' + JSON.stringify(metadata))))
      chunks.push(bytes.subarray(offset, end))
      ended = true
      break
    }
    if (!isPreviousSnapshot) chunks.push(bytes.subarray(offset, end))
    offset = end
  }
  if (!ended) throw new Error('Chart PNG is missing its ending.')
  const total = chunks.reduce((sum, chunk) => sum + chunk.length, 0)
  if (total > MAX_PNG_BYTES) throw new Error('Chart PNG exceeds the 2 MiB limit.')
  const result = new Uint8Array(total)
  let position = 0
  for (const chunk of chunks) { result.set(chunk, position); position += chunk.length }
  return toDataUrl(result)
}

export function annotateChartCapture(screenshot, snapshot) {
  const metadata = snapshotCaptureMetadata(snapshot)
  if (!screenshot || !Number.isInteger(screenshot.width) || !Number.isInteger(screenshot.height) ||
      screenshot.width < 1 || screenshot.height < 1) throw new Error('The chart has no visible pixels to capture.')
  const width = screenshot.width
  const fontSize = Math.max(10, Math.min(20, width / 50))
  const padding = Math.max(10, Math.round(fontSize * 0.8))
  const lineHeight = Math.ceil(fontSize * 1.5)
  const headerHeight = padding * 2 + lineHeight * 4
  const footerHeight = lineHeight + padding
  if (width > 4096 || screenshot.height + headerHeight + footerHeight > 4096) throw new Error('Chart dimensions exceed the capture limit. Reduce the chart size.')
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = screenshot.height + headerHeight + footerHeight
  const context = canvas.getContext('2d')
  if (!context) throw new Error('Chart capture is unavailable in this browser.')
  context.fillStyle = '#101720'
  context.fillRect(0, 0, canvas.width, canvas.height)
  context.fillStyle = '#e1eaf4'
  context.font = `${fontSize}px system-ui, sans-serif`
  context.textBaseline = 'top'
  const labels = [
    `${metadata.symbol} · ${metadata.timeframe} · Frozen decision snapshot`,
    `Cutoff UTC: ${metadata.as_of}`,
    `Completed candle UTC: ${metadata.candle_timestamp}`,
    `Snapshot: ${metadata.snapshot_id.slice(0, 23)}… · recorded observations`,
  ]
  labels.forEach((label, index) => context.fillText(label, padding, padding + lineHeight * index, width - padding * 2))
  context.drawImage(screenshot, 0, headerHeight)
  // Lightweight Charts' DOM attribution may not be present in its canvas export.
  context.fillStyle = '#8493a5'
  context.font = `${Math.max(9, fontSize * 0.75)}px system-ui, sans-serif`
  context.fillText('TradingView Lightweight Charts™ · tradingview.com · Analysis only', padding,
    headerHeight + screenshot.height + padding / 2, width - padding * 2)
  return embedSnapshotMetadata(canvas.toDataURL('image/png'), metadata)
}
