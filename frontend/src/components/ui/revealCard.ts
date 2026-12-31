/** On narrow screens the card sits under the list: bring it into view when it is off screen. */
export function revealCard(card: HTMLElement | null) {
  if (card && card.getBoundingClientRect().top > window.innerHeight * 0.7)
    card.scrollIntoView({ block: 'start' })
}
