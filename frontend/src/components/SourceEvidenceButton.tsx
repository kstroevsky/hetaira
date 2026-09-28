export function SourceEvidenceButton({
  messageId,
  revisionId,
  onOpenEvidence,
  label = 'Открыть source evidence',
}: {
  messageId: string
  revisionId?: string | null
  onOpenEvidence: (messageId: string) => void
  label?: string
}) {
  return (
    <button
      className="source-evidence-button"
      aria-label={`${label}: ${messageId}`}
      onClick={() => onOpenEvidence(messageId)}
      type="button"
    >
      {label}
      <small>
        message {messageId.slice(0, 8)}
        {revisionId ? ` · revision ${revisionId.slice(0, 8)}` : ''}
      </small>
    </button>
  )
}
