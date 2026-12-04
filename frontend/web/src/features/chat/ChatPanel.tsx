import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUp, Square } from 'lucide-react'
import { FileIcon } from '../../components/FileIcon'
import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api, type DocumentOut, type Feedback, type MessageOut, type RewriteStyle, type SessionOut } from '../../lib/api'
import { postSse } from '../../lib/sse'
import { useUi } from '../../stores/ui'
import { applyEvent, numbered, startAnswer, stopAnswer, type LiveAnswer } from './answerReducer'
import { ShareDialog } from '../share/ShareDialog'
import { AssistantMessage } from './AssistantMessage'
import { ModelControls } from './ModelControls'
import { useModelChoice } from './modelChoice'
import { askPlaceholder } from './askLabel'
import { useAnswering } from '../../stores/answering'
import { UserTurn } from './MessageActions'
import { starterQuestions } from './starters'
import { DictationBar, DictationText, MicButton } from './dictation/DictationBar'
import { dictationSupported, useDictation } from './dictation/useDictation'
import { SelectionChip } from '../selection/SelectionChip'
import { savedOf, selectionBody, useSelection, type Picked } from '../selection/store'

const TOP_GAP = 24 // the question's distance from the top of the panel when it opens there (= the list's top padding)
const BOTTOM_PAD = 32 // the list's bottom padding

export function ChatPanel({ session, doc }: { session: SessionOut; doc: DocumentOut }) {
  const qc = useQueryClient()
  const ready = doc.status === 'ready'
  const history = useQuery({ queryKey: ['messages', session.id], queryFn: () => api.messages(session.id), enabled: ready })
  const outline = useQuery({ queryKey: ['outline', doc.id], queryFn: () => api.outline(doc.id), enabled: ready, staleTime: Infinity })
  const [live, setLive] = useState<LiveAnswer | null>(null)
  const [sharing, setSharing] = useState<string | null>(null) // the answer whose share dialog is open
  // A saved rating goes into the cached history, so a re-render (or the live answer turning saved) keeps it.
  const rated = (id: string, feedback: Feedback | null) =>
    qc.setQueryData<MessageOut[]>(['messages', session.id], (old) => old?.map((m) => (m.id === id ? { ...m, feedback } : m)))
  const [draft, setDraft] = useState('')
  const abort = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const dictation = useDictation()
  const dictating = dictation.phase !== 'idle'
  const [dictateBase, setDictateBase] = useState('') // the draft when dictation started; speech goes after it
  const scroller = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const stick = useRef(true) // follow the bottom as content grows (on open; or once the reader scrolls down there)
  // The latest turn opens at the top of the panel, like ChatGPT and Claude: the question just asked sits at the top,
  // its answer streams below it, earlier turns are above (scroll up to see them). A spacer after the last answer gives
  // that turn at least a panel's height, so it can reach the top even while the answer is short.
  const lastQuestion = useRef<HTMLDivElement>(null)
  const spacer = useRef<HTMLDivElement>(null)
  const [room, setRoom] = useState(0)
  const anchor = useRef(false) // scroll the new question to the top after the next render
  const anchoring = useRef(false) // our own smooth scroll is running: its scroll events aren't the reader's
  const activate = useUi((s) => s.activate)
  const busy = live?.status === 'streaming'
  const choice = useModelChoice()
  const attached = useSelection((s) => s.attached)
  const focusTick = useSelection((s) => s.focus)
  // "Ask about this" in the viewer puts the selection on the composer and the cursor in it.
  useEffect(() => {
    if (focusTick) input.current?.focus()
  }, [focusTick])
  useEffect(() => () => useSelection.getState().clear(), [session.id])

  /** Space needed below the latest turn for its question to reach the top of the panel. */
  const measureRoom = useCallback(() => {
    const el = scroller.current
    const q = lastQuestion.current
    const end = spacer.current
    if (!el || !q || !end) return 0
    const turn = end.getBoundingClientRect().top - q.getBoundingClientRect().top // question + answer, spacer excluded
    const next = Math.max(0, Math.round(el.clientHeight - TOP_GAP - turn - BOTTOM_PAD))
    setRoom(next)
    return next
  }, [])

  // Scroll only the conversation itself. scrollIntoView would also scroll every ancestor, the page included, and
  // shift the whole app up (owner bug report 2026-11-29). Before paint, with the room measured first: opening a
  // conversation painted it at the top, then jumped down a frame later, then moved again when the room arrived.
  useLayoutEffect(() => {
    const el = scroller.current
    if (!stick.current || !el) return
    const end = spacer.current
    if (end) end.style.height = `${measureRoom()}px`
    el.scrollTop = el.scrollHeight
  }, [history.data, live, measureRoom])
  // A new question: give its turn room, then glide it to the top of the panel.
  useLayoutEffect(() => {
    const el = scroller.current
    const q = lastQuestion.current
    if (!anchor.current || !el || !q) return
    anchor.current = false
    const end = spacer.current
    if (end) end.style.height = `${measureRoom()}px` // now, not after the state update: the scroll needs the room
    const top = el.scrollTop + q.getBoundingClientRect().top - el.getBoundingClientRect().top - TOP_GAP
    const smooth = !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    anchoring.current = true
    const done = () => {
      anchoring.current = false
      el.removeEventListener('scrollend', done)
    }
    el.addEventListener('scrollend', done)
    window.setTimeout(done, 900) // browsers without scrollend
    if (typeof el.scrollTo === 'function') el.scrollTo({ top, behavior: smooth ? 'smooth' : 'auto' })
    else el.scrollTop = top
  })
  // Content grows (the answer reveals a few characters per frame, smoothReveal.ts) and the panel resizes: keep the
  // room right, and follow the bottom only when the reader chose to be there.
  useEffect(() => {
    const el = scroller.current
    const body = content.current
    if (!el || !body || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => {
      measureRoom()
      if (stick.current && !anchoring.current) el.scrollTop = el.scrollHeight
    })
    ro.observe(body)
    ro.observe(el)
    return () => ro.disconnect()
  }, [measureRoom])
  useEffect(() => () => abort.current?.abort(), [session.id])
  // While an answer streams, leaving this conversation asks first (StopAnswerDialog), and so does closing the tab.
  const setStop = useAnswering((s) => s.setStop)
  useEffect(() => {
    if (!busy) return
    setStop(() => abort.current?.abort())
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => {
      setStop(null)
      window.removeEventListener('beforeunload', warn)
    }
  }, [busy, setStop])

  /** Ask `question`; with `replaceFrom` (an earlier question's id) it is an edit: that question and everything after
   * it are replaced, on the server and at once on screen. */
  /** Asks `question`; `replaceFrom` edits an earlier question, `rewrite` asks an earlier answer's question again in a
   * style (the server reads the saved question; `question` is only shown while it streams). */
  async function ask(question: string, replaceFrom?: string, rewrite?: { of: string; style: RewriteStyle }, sel?: Picked | null) {
    const q = question.trim()
    if (!q || busy || !ready) return
    if (replaceFrom) {
      qc.setQueryData<MessageOut[]>(['messages', session.id], (old) => {
        const i = old?.findIndex((m) => m.id === replaceFrom) ?? -1
        return old && i >= 0 ? old.slice(0, i) : old
      })
    }
    setDraft('')
    if (sel) useSelection.getState().clear()
    stick.current = false // the new turn opens at the top; the answer grows below it without dragging the view
    anchor.current = true
    setLive(startAnswer(q, rewrite?.style, sel ? savedOf(sel) : undefined))
    abort.current = new AbortController()
    try {
      const body = {
        question: q,
        model: choice.current?.id,
        thinking: choice.level,
        ...(replaceFrom ? { replace_from: replaceFrom } : {}),
        ...(rewrite ? { rewrite_of: rewrite.of, style: rewrite.style } : {}),
        ...(sel ? { selection: selectionBody(sel) } : {}),
      }
      await postSse(`/api/sessions/${session.id}/messages`, body, (e) => setLive((a) => (a ? applyEvent(a, e) : a)), abort.current.signal)
    } catch (err) {
      if ((err as Error).name === 'AbortError') setLive((a) => a && stopAnswer(a))
      else setLive((a) => a && { ...a, status: 'error', error: 'Connection lost. Try again.' })
    }
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['messages', session.id] }),
      qc.invalidateQueries({ queryKey: ['sessions'] }), // title + recency
      qc.invalidateQueries({ queryKey: ['me'] }), // plan usage meter
    ])
    // Hand over to history once the server has the answer; otherwise keep the local one (error, or a stop that
    // happened before the server started answering).
    const saved = qc.getQueryData<MessageOut[]>(['messages', session.id]) ?? []
    setLive((a) => (!a || saved.some((m) => m.id === a.id) ? null : a.status === 'error' || a.status === 'stopped' ? a : null))
  }

  const withSpoken = (spoken: string) =>
    spoken ? (dictateBase.trim() ? `${dictateBase.replace(/\s*$/, ' ')}${spoken}` : spoken) : dictateBase
  const startDictation = () => {
    setDictateBase(draft)
    void dictation.start()
  }
  const stopDictation = async () => {
    const shown = dictation.text
    const final = await dictation.stop()
    setDraft(withSpoken(final ?? shown))
    input.current?.focus()
  }
  const cancelDictation = () => {
    dictation.cancel()
    input.current?.focus()
  }
  // While dictating: Enter keeps the text, Esc throws it away (wherever focus is).
  useEffect(() => {
    if (!dictating) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') cancelDictation()
      else if (e.key === 'Enter') {
        e.preventDefault()
        void stopDictation()
      } else return
      e.stopPropagation()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  })

  // Keyboard: "/" focuses the composer, "[" / "]" step through the latest answer's citations.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, textarea, [contenteditable]')) return
      if (e.key === '/') {
        e.preventDefault()
        input.current?.focus()
        return
      }
      if (e.key !== '[' && e.key !== ']') return
      const last = [...(history.data ?? [])].reverse().find((m) => m.role === 'assistant' && m.segments.some((s) => s.citations.length))
      if (!last) return
      const cites = numbered(last.segments).flatMap((s) => s.numbered)
      const cur = useUi.getState().active
      const idx = cur?.key.startsWith(`${last.id}:`) ? cur.n - 1 : -1
      const next = cites[(idx + (e.key === ']' ? 1 : -1) + cites.length) % cites.length]
      if (next) activate(`${last.id}:${next.n}`, next.n, next.c)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [history.data, activate])

  const messages = history.data ?? []
  const showLive = live && !(live.id && messages.some((m) => m.id === live.id))
  // The question is saved as soon as it's asked: never show it twice once history has it.
  const lastMsg = messages.at(-1)
  const questionSaved =
    !!live &&
    (messages.some((m) => m.id === live.userMessageId) || (lastMsg?.role === 'user' && lastMsg.content === live.question))
  // The question the latest turn starts with: the live one until history has it, else the last saved question.
  const lastQuestionId = showLive && live && !questionSaved ? null : [...messages].reverse().find((m) => m.role === 'user')?.id
  const canEdit = ready && !busy
  const empty = ready && history.isSuccess && messages.length === 0 && !live
  const starters = starterQuestions(outline.data ?? [])

  return (
    <section className="flex h-full min-w-0 flex-col bg-bg" aria-label="Conversation">
      <div
        ref={scroller}
        // No browser scroll anchoring: this panel places the view itself (question pinned at the top, or following
        // the bottom). Anchoring shifted the whole chat by a line and back each time the answer grew (the spacer
        // shrinks a frame later), and could cancel the glide to a new question (owner report 2026-11-30).
        className="min-h-0 flex-1 overflow-y-auto [overflow-anchor:none]"
        onScroll={(e) => {
          if (anchoring.current) return
          const el = e.currentTarget
          // While the turn fits under its question (room left), never follow. Once the answer runs past the panel,
          // following resumes only if the reader scrolls down to its end themselves.
          stick.current = room === 0 && el.scrollHeight - el.scrollTop - el.clientHeight < 80
        }}
      >
        <div ref={content} className="mx-auto flex max-w-[78ch] flex-col gap-6 px-4 pb-6 pt-4">
          {empty && (
            <div className="pt-[12vh]">
              <span className="inline-flex items-center gap-2 rounded-full border border-line py-1 pl-2 pr-3 text-[0.8125rem] text-muted">
                <FileIcon format={doc.format} filename={doc.filename} size={18} />
                {doc.title}
                {doc.extent && `, ${doc.extent}`}
              </span>
              <p className="mt-5 font-serif text-[1.75rem] leading-[2.25rem] tracking-[-0.01em] text-fg">What would you like to know?</p>
              <p className="mt-2 text-muted">Answers quote the document and link to the exact passage.</p>
              {starters.length > 0 && (
                <div className="mt-8">
                  <p className="text-[0.8125rem] text-muted">Or start with a section</p>
                  <ul className="mt-2 divide-y divide-line border-y border-line">
                    {starters.map((s) => (
                      <li key={s.label}>
                        <button
                          onClick={() => void ask(s.question)}
                          aria-label={s.question}
                          className="group flex w-full items-baseline gap-3 px-1 py-2.5 text-left hover:bg-surface/50"
                        >
                          <span className="min-w-0 flex-1 truncate font-serif text-[1rem] text-fg group-hover:text-accent">{s.label}</span>
                          <span className="shrink-0 text-[0.75rem] tabular-nums text-muted">{s.ref}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
          {messages.map((m, i) =>
            m.role === 'user' ? (
              // A question with no saved reply (older failures): still answer it, so the conversation reads right.
              messages[i + 1]?.role === 'user' || (i === messages.length - 1 && !live) ? (
                <Fragment key={m.id}>
                  <UserTurn text={m.content} style={m.rewrite?.style} selection={m.selection} ref={m.id === lastQuestionId ? lastQuestion : undefined} onEdit={canEdit ? (q) => void ask(q, m.id) : undefined} />
                  <AssistantMessage id={`${m.id}:missing`} segments={[]} status="error" error="No answer was saved for this question. Try asking again." />
                </Fragment>
              ) : (
                <UserTurn key={m.id} text={m.content} style={m.rewrite?.style} selection={m.selection} ref={m.id === lastQuestionId ? lastQuestion : undefined} onEdit={canEdit ? (q) => void ask(q, m.id) : undefined} />
              )
            ) : (
              <Fragment key={m.id}>
                <AssistantMessage id={m.id} segments={m.segments} status={m.status} reasoning={m.reasoning} suggestion={m.suggestion} followups={m.followups} onAsk={canEdit && !showLive && i === messages.length - 1 /* only the latest answer offers follow-ups */ ? (q) => void ask(q) : undefined} web={m.web} thinkingMs={m.thinking_ms} error={m.error} sessionId={session.id} feedback={m.feedback} onFeedback={rated} onRewrite={canEdit && messages[i - 1]?.role === 'user' ? (style) => void ask(messages[i - 1].content, undefined, { of: m.id, style }) : undefined} onShare={() => setSharing(m.id)} createdAt={m.created_at} />
                {/* Quotes are kept as answered; after the owner corrects the text they may read differently. */}
                {doc.corrected_at && Date.parse(m.created_at) < Date.parse(doc.corrected_at) && m.segments.some((s) => s.citations.length) && (
                  <p className="-mt-5 pl-[46px] font-sans text-[0.8125rem] leading-5 text-muted">Corrected since this answer: its quotes show the earlier wording.</p>
                )}
              </Fragment>
            ),
          )}
          {showLive && live && !questionSaved && <UserTurn text={live.question} style={live.style} selection={live.selection} ref={lastQuestion} />}
          {showLive && live && (
            <AssistantMessage
              id={live.id ?? 'live'}
              segments={live.segments}
              status={live.status}
              closest={live.closest}
              error={live.error}
              route={live.route}
              blocks={live.blocks}
              reasoning={live.reasoning}
              followups={live.followups}
              onAsk={canEdit ? (q) => void ask(q) : undefined}
              web={live.web}
              webSearching={live.webSearching}
              thinkingStartedAt={live.thinkingStartedAt}
              thinkingMs={live.thinkingMs}
              sessionId={live.id && live.status !== 'streaming' ? session.id : undefined}
              onFeedback={rated}
              live
            />
          )}
          {/* Room for the latest turn to open at the top (measureRoom); 0 once its answer fills the panel. */}
          <div ref={spacer} aria-hidden style={{ height: room, flex: 'none' }} />
        </div>
      </div>
      <form
        className="mx-auto w-full max-w-[78ch] px-4 pb-2"
        onSubmit={(e) => {
          e.preventDefault()
          void ask(draft, undefined, undefined, attached)
        }}
      >
        <div className={`rounded-2xl border bg-surface px-3 pb-2.5 pt-3 transition-colors duration-300 ${attached ? 'border-accent/45' : 'border-line'}`}>
          {attached && !dictating && <SelectionChip key={attached.text + attached.label} picked={attached} onRemove={() => useSelection.getState().clear()} />}
          {dictating ? (
            <DictationText base={dictateBase} spoken={dictation.text} />
          ) : (
          <textarea
            ref={input}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value)
              if (dictation.error) dictation.clearError()
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void ask(draft, undefined, undefined, attached)
              }
            }}
            rows={1}
            maxLength={choice.maxChars}
            disabled={!ready}
            placeholder={attached ? 'Ask about the selection…' : askPlaceholder(doc.format, ready)}
            aria-label={askPlaceholder(doc.format, true)}
            className="block max-h-48 min-h-7 w-full resize-none bg-transparent px-1 text-[0.9375rem] leading-6 text-fg outline-none [field-sizing:content] placeholder:text-muted disabled:cursor-not-allowed"
          />
          )}
          {dictation.error && !dictating && (
            <p role="alert" className="px-1 pt-1 text-[0.8125rem] text-warn">
              {dictation.error}
            </p>
          )}
          {dictating ? (
            <div className="mt-2">
              <DictationBar
                phase={dictation.phase}
                analyser={dictation.analyser}
                startedAt={dictation.startedAt}
                onCancel={cancelDictation}
                onStop={() => void stopDictation()}
              />
            </div>
          ) : (
          <div className="mt-2 flex items-center justify-between gap-2">
            <span className="ml-auto flex shrink-0 items-center gap-1">
              <ModelControls />
              <span
                className={`px-1 text-[0.75rem] tabular-nums ${draft.length > choice.maxChars * 0.9 ? 'text-warn' : 'text-muted/80'}`}
                aria-label={`${draft.length} of ${choice.maxChars} characters`}
                title="Characters used of the question limit"
              >
                {draft.length.toLocaleString()} / {choice.maxChars.toLocaleString()}
              </span>
              {dictationSupported() && <MicButton onClick={startDictation} disabled={!ready || busy} />}
            </span>
            {busy ? (
              <button type="button" onClick={() => abort.current?.abort()} aria-label="Stop answering" className="grid size-8 shrink-0 place-items-center rounded-lg bg-line text-fg hover:bg-muted/30">
                <Square size={12} fill="currentColor" />
              </button>
            ) : (
              <button
                type="submit"
                disabled={!ready || !draft.trim()}
                aria-label="Send"
                className="grid size-8 shrink-0 place-items-center rounded-lg bg-accent text-on-accent hover:bg-accent-strong disabled:bg-line disabled:text-muted"
              >
                <ArrowUp size={17} strokeWidth={2.25} />
              </button>
            )}
          </div>
          )}
        </div>
        <p className="mt-2 text-center text-[0.75rem] leading-4 text-muted/80">
          EveryDoc may make mistakes. Verify important information.
        </p>
      </form>
      {sharing &&
        (() => {
          const i = messages.findIndex((m) => m.id === sharing)
          const answer = messages[i]
          if (!answer) return null
          return (
            <ShareDialog
              sessionId={session.id}
              messageId={answer.id}
              title={session.title ?? doc.title}
              question={messages[i - 1]?.role === 'user' ? messages[i - 1].content : ''}
              segments={answer.segments}
              onClose={() => setSharing(null)}
            />
          )
        })()}
    </section>
  )
}
