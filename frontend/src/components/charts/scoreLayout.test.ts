import { describe, expect, it } from 'vitest'

import { layoutScore } from './scoreLayout'

const day = 24 * 60 * 60 * 1000
const at = (i: number) => Date.UTC(2024, 0, 1) + i * day

describe('layoutScore', () => {
  it('keeps marks in order and inside the plot when every message is its own session', () => {
    const times = Array.from({ length: 200 }, (_, i) => at(i))
    const { x, breaks } = layoutScore(times, 144, 802)

    expect(breaks).toHaveLength(200)
    expect(Math.min(...x)).toBeGreaterThanOrEqual(144)
    expect(Math.max(...x)).toBeLessThanOrEqual(802)
    expect(x.every((value, i) => i === 0 || value > x[i - 1])).toBe(true)
  })

  it('labels only the dates that have room, and adds the year when sessions span years', () => {
    const times = Array.from({ length: 60 }, (_, i) => at(i * 10))
    const labelled = layoutScore(times, 144, 802).breaks.filter((b) => b.label)

    expect(labelled.length).toBeGreaterThan(1)
    for (let i = 1; i < labelled.length; i += 1) {
      expect(labelled[i].labelX - labelled[i - 1].labelX).toBeGreaterThanOrEqual(96)
    }
    expect(labelled[0].label).toBe('1 янв 2024')
    expect(labelled.at(-1)!.labelX).toBeLessThanOrEqual(802 - 96)
  })

  it('splits sessions only after eight hours of silence', () => {
    const { breaks } = layoutScore([at(0), at(0) + 60_000, at(1)], 144, 802)
    expect(breaks.map((b) => b.label)).toEqual(['1 января', '2 января'])
  })
})
