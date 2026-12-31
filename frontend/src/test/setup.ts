import { configure } from '@testing-library/react'

/* Lazily loaded views can need more than the default second on a busy machine. */
configure({ asyncUtilTimeout: 4000 })
