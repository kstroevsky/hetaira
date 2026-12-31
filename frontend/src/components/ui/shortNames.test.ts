import { describe, expect, it } from 'vitest'

import { shortColNames, shortRowNames } from './shortNames'

describe('short names for a narrow matrix', () => {
  it('keeps plain first names when nobody shares them', () => {
    expect(shortRowNames(['Иван П.', 'Елена М.', 'Константинополь Ф.'])).toEqual(['Иван', 'Елена', 'Констант…'])
    expect(shortColNames(['Иван П.', 'Елена М.'])).toEqual(['Ив', 'Ел'])
  })

  it('tells namesakes apart by what differs in their names', () => {
    const names = ['Алексей К.', 'Алексей К. (телефон)', 'Мария С.']
    expect(shortRowNames(names)).toEqual(['Алекс. К.', 'Ал. (тел.)', 'Мария'])
    expect(shortColNames(names)).toEqual(['АК', 'Ат', 'Ма'])
    expect(shortRowNames(['Ольга Смирнова', 'Ольга Ветрова'])).toEqual(['Оль. Сми.', 'Оль. Вет.'])
  })

  it('tells apart different names that start alike', () => {
    expect(shortColNames(['Анна', 'Андрей', 'Антон'])).toEqual(['Ан', 'Ад', 'Ат'])
  })

  it('numbers people whose names are the same to the letter', () => {
    expect(shortRowNames(['Олег', 'Олег'])).toEqual(['Олег 1', 'Олег 2'])
    expect(new Set(shortColNames(['Олег', 'Олег', 'Олег'])).size).toBe(3)
  })
})
