import { afterEach, expect, it, vi } from 'vitest'
import { frozenSnapshot, frozenProps, validPng, pngChunks } from './chartCaptureFixtures'
import { annotateChartCapture, assertFrozenChartMatch, embedSnapshotMetadata, snapshotCaptureMetadata, SNAPSHOT_PNG_KEYWORD } from '../src/services/chartCapture'

afterEach(() => vi.restoreAllMocks())

it('accepts only an exact completed frozen chart and preserves unknown volume', () => {
  expect(() => assertFrozenChartMatch(frozenSnapshot(), frozenProps())).not.toThrow()
  expect(snapshotCaptureMetadata(frozenSnapshot())).toEqual({ snapshot_id: 'ds_' + 'a'.repeat(64),
    symbol: 'AAPL', timeframe: '1m', as_of: '2026-11-09T15:05:10+00:00', candle_timestamp: '2026-11-09T15:04:00Z' })
})

it.each(['live', 'timeframe', 'price', 'future', 'forming', 'sma', 'cutoff'])('rejects %s data instead of capturing it', kind => {
  const snapshot = frozenSnapshot(), props = frozenProps(snapshot)
  if (kind === 'live') props.mode = 'live'
  if (kind === 'timeframe') props.timeframe = '5m'
  if (kind === 'price') props.observations[0].close = 999
  if (kind === 'future') props.observations.push({ ...props.observations[0], event_time: '2026-11-09T15:06:00Z' })
  if (kind === 'forming') props.observations[0].is_complete = false
  if (kind === 'sma') props.sma = { ...props.sma, points: [{ ...snapshot.sma_points[0], short: 999 }] }
  if (kind === 'cutoff') snapshot.as_of = '2026-11-09T15:04:30Z'
  expect(() => assertFrozenChartMatch(snapshot, props)).toThrow()
})

it('embeds a matching snapshot once while retaining image chunks and valid CRCs', () => {
  const input = validPng()
  const metadata = snapshotCaptureMetadata(frozenSnapshot())
  const captured = embedSnapshotMetadata(input, metadata)
  const chunks = pngChunks(captured)
  expect(chunks.map(chunk => chunk.type)).toEqual(['IHDR', 'IDAT', 'tEXt', 'IEND'])
  expect(chunks.every(chunk => chunk.crc === chunk.actualCrc)).toBe(true)
  const text = chunks.find(chunk => chunk.type === 'tEXt').payload.toString()
  expect(text.slice(0, SNAPSHOT_PNG_KEYWORD.length + 1)).toBe(SNAPSHOT_PNG_KEYWORD + '\0')
  expect(JSON.parse(text.slice(SNAPSHOT_PNG_KEYWORD.length + 1))).toEqual(metadata)
  expect(chunks.find(chunk => chunk.type === 'IDAT').payload).toEqual(pngChunks(input).find(chunk => chunk.type === 'IDAT').payload)
  expect(pngChunks(embedSnapshotMetadata(captured, metadata)).filter(chunk => chunk.type === 'tEXt')).toHaveLength(1)
})

it.each(['data:image/jpeg;base64,AA==', 'data:image/png;base64,broken', 'data:image/png;base64,' + 'A'.repeat(3_000_000)])('rejects invalid or oversized export bytes', input => {
  expect(() => embedSnapshotMetadata(input, snapshotCaptureMetadata(frozenSnapshot()))).toThrow()
})

it('rejects corrupted PNG checksums', () => {
  const bytes = Buffer.from(validPng().split(',')[1], 'base64')
  bytes[20] ^= 1
  expect(() => embedSnapshotMetadata('data:image/png;base64,' + bytes.toString('base64'), snapshotCaptureMetadata(frozenSnapshot()))).toThrow(/checksum/)
})

it('composes actual chart pixels with visible context and attribution', () => {
  const context = { fillRect: vi.fn(), fillText: vi.fn(), drawImage: vi.fn() }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context)
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockReturnValue(validPng())
  const screenshot = document.createElement('canvas')
  screenshot.width = 800; screenshot.height = 400
  const output = annotateChartCapture(screenshot, frozenSnapshot())
  expect(context.drawImage).toHaveBeenCalledWith(screenshot, 0, expect.any(Number))
  const labels = context.fillText.mock.calls.map(call => call[0]).join('\n')
  expect(labels).toContain('AAPL · 1m')
  expect(labels).toContain('Cutoff UTC: 2026-11-09T15:05:10+00:00')
  expect(labels).toContain('Completed candle UTC: 2026-11-09T15:04:00Z')
  expect(labels).toContain('TradingView Lightweight Charts')
  expect(pngChunks(output).some(chunk => chunk.type === 'tEXt')).toBe(true)
})

it('reports missing pixels and unavailable browser canvas support', () => {
  expect(() => annotateChartCapture({ width: 0, height: 0 }, frozenSnapshot())).toThrow(/visible pixels/)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  expect(() => annotateChartCapture({ width: 800, height: 400 }, frozenSnapshot())).toThrow(/unavailable/)
})
