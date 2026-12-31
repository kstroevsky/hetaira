/** The part of a name that tells it from its namesakes: a surname, an initial or a note in brackets. */
function ownPart(words: string[], others: string[][]): string {
  const at = words.findIndex((word, i) => i > 0 && others.some((other) => other[i] !== word))
  return words[at > 0 ? at : words.length - 1] ?? ''
}

function numbered(labels: string[], fit: (label: string, n: number) => string): string[] {
  const seen = new Map<string, number>()
  const total = new Map<string, number>()
  for (const label of labels) total.set(label, (total.get(label) ?? 0) + 1)
  return labels.map((label) => {
    if ((total.get(label) ?? 0) < 2) return label
    const n = (seen.get(label) ?? 0) + 1
    seen.set(label, n)
    return fit(label, n)
  })
}

const wordsOf = (name: string) => name.trim().split(/\s+/)
const namesakes = (words: string[], all: string[][]) =>
  all.filter((other) => other !== words && other[0] === words[0])

const ROW_LENGTH = 9

/** First names for the rows of a narrow matrix. Namesakes keep the part that tells them apart. */
export function shortRowNames(names: string[]): string[] {
  const all = names.map(wordsOf)
  const labels = all.map((words) => {
    const others = namesakes(words, all)
    if (others.length === 0 || words.length < 2) {
      return words[0].length > ROW_LENGTH ? `${words[0].slice(0, ROW_LENGTH - 1)}…` : words[0]
    }
    const own = ownPart(words, others)
    const part = own.startsWith('(')
      ? `(${own.replace(/[()]/g, '').slice(0, 3)}.)`
      : own.length > 4
        ? `${own.slice(0, 3)}.`
        : own
    return `${words[0].slice(0, Math.max(2, ROW_LENGTH - 2 - part.length))}. ${part}`
  })
  return numbered(labels, (label, n) => `${label.slice(0, ROW_LENGTH - 2)} ${n}`)
}

/** Two letters for the columns of the same matrix, different for every person where possible. */
export function shortColNames(names: string[]): string[] {
  const all = names.map(wordsOf)
  const plain = all.map(([first]) => first.slice(0, 2))
  const labels = all.map((words, i) => {
    const same = all.filter((other, j) => j !== i && plain[j] === plain[i])
    if (same.length === 0) return plain[i]
    const twins = namesakes(words, all)
    const [first] = words
    if (twins.length > 0) {
      const own = ownPart(words, twins).replace(/[()]/g, '')
      return words.length > 1 ? first[0] + own.slice(0, 1) : plain[i]
    }
    const at = [...first].findIndex((letter, k) => k > 0 && same.some(([other]) => other[k] !== letter))
    return at > 0 ? first[0] + first[at] : plain[i]
  })
  return numbered(labels, (label, n) => `${label[0]}${n}`)
}
