import { MathText } from './TeX'

/** Up to 3 follow-up questions under the latest answer, branching off one stem; clicking one asks it. */
export function Followups({ questions, onAsk }: { questions: string[]; onAsk: (question: string) => void }) {
  if (!questions.length) return null
  return (
    // The tree hangs in the answer's gutter (its stem under the mark), so the questions line up with the answer text.
    <nav aria-label="Follow-up questions" className="-ml-[var(--ad-gutter)] mt-4 font-sans">
      <ul className="ad-followups">
        {questions.map((q) => (
          <li key={q}>
            <svg className="ad-followup-tip" width="7" height="10" viewBox="0 0 7 10" aria-hidden>
              <path d="M1 1l4.5 4L1 9" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <button
              type="button"
              onClick={() => onAsk(q)}
              className="block text-left text-[0.875rem] leading-[1.375rem] text-muted decoration-dotted underline-offset-4 hover:text-fg hover:underline focus-visible:underline"
            >
              <MathText text={q} />
            </button>
          </li>
        ))}
      </ul>
    </nav>
  )
}
