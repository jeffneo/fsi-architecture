import { useMemo, useState } from 'react'
import type { J } from '../api'
import { BaselineBody, Frame, PathViewer, Toggle } from '../components'
import { PERSONAS } from '../format'
import { evidencePaths } from '../graph'
import { useApp, useView, useViews, type Loaded } from '../state'

export function Answer({ body, compact }: { body: J; compact?: boolean }) {
  if (body.abstained) {
    return (
      <div className="answer abstained">
        <div className="answer-tag">Abstained · {body.abstentionReason}</div>
        <p>{body.answer}</p>
      </div>
    )
  }
  return (
    <div className="answer">
      <div className="answer-tag">
        {body.retrieval === 'graph' ? 'Graph retrieval' : 'Vector-only retrieval'} · {body.answerMode}
        {body.definitionUsed ? ` · definition ${body.definition?.definitionId}` : ''}
      </div>
      {!compact && body.claims?.length ? (
        <ol className="claims">
          {body.claims.map((c: J) => (
            <li key={c.id}>
              {c.text}
              <div className="support">
                {c.support.map((s: J, i: number) =>
                  s.type === 'span' ? (
                    <span key={i} className="cite" title={s.quote}>
                      {s.docId} p{s.page} ¶{s.paragraph}
                    </span>
                  ) : (
                    <span key={i} className="rec">{s.label} {s.id}</span>
                  ),
                )}
              </div>
            </li>
          ))}
        </ol>
      ) : (
        <p>{body.answer}</p>
      )}
    </div>
  )
}

function Redactions({ body }: { body: J }) {
  const x = body.exclusions ?? {}
  const total = Object.values(x).reduce((a: number, v) => a + (typeof v === 'number' ? v : 0), 0)
  if (!total) return null
  return <p className="note">Render filter: {Object.entries(x).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join(', ')}.</p>
}

export function SceneE() {
  const { status } = useApp()
  const views = useViews('E')
  const [persona, setPersona] = useState('research')
  const graphView = views.find((v) => v.id === (persona === 'research' ? 'e.graph' : 'e.restricted'))
  const loaded = useView(graphView)
  const text: Loaded = useView(views.find((v) => v.id === 'e.text'))
  const b = loaded.result?.body
  const graph = useMemo(() => evidencePaths(b?.paths ?? []), [b])
  return (
    <Frame scene="E" persona={persona} loaded={loaded}
      tools={
        <>
          <Toggle value={persona} onChange={setPersona} options={['research', 'credit_analyst'].map((p) => ({ id: p, label: PERSONAS[p] }))} />
          {status?.filingRemoved && <span className="chip bad">Filing F2 removed from the document store</span>}
        </>
      }
      baseline={
        <BaselineBody loaded={text}>
          {(t: J) => (
            <>
              <p className="method">Vector-only retrieval over authorized chunks, same question, same persona and cutoff.</p>
              <Answer body={t} />
              <p className="note">Nearest passages by text similarity: {t.retrieved?.map((r: J) => r.docId).join(', ')}.</p>
            </>
          )}
        </BaselineBody>
      }>
      {b && (
        <>
          <p className="question">“{graphView?.body?.question}” · as of {graphView?.asOf?.slice(0, 10)}</p>
          <Answer body={b} />
          <Redactions body={b} />
          {b.paths?.length > 0 && <PathViewer graph={graph} height={220} />}
          {b.calculation?.length > 0 && (
            <p className="note">
              Calculation: {b.calculation[0].method}. Tools called: {b.toolsCalled?.join(', ')}.
            </p>
          )}
        </>
      )}
    </Frame>
  )
}
