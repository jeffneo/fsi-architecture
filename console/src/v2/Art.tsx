// Each architecture drawn as it is used, round Neo4j on the home page: a topic for Kafka, tables for the systems of
// record, snapshot layers for the lake, a scoreboard for the models, a chat for GraphRAG, a lineage chain for the
// pricing incident and two versions of a definition for the ontology. Atmosphere, not data: the only words are the
// fixture names the README and the catalog use; everything else is a skeleton bar.

import type { ReactNode } from 'react'

function Win({ title, children, className = '' }: { title: string; children: ReactNode; className?: string }) {
  return (
    <div className={`art-win ${className}`}>
      <div className="art-win-bar"><i /><i /><i /><span>{title}</span></div>
      <div className="art-win-body">{children}</div>
    </div>
  )
}

const Skel = ({ w, tone }: { w: number; tone?: boolean }) => <span className={`skel ${tone ? 'tone' : ''}`} style={{ width: `${w}%` }} />

/** A: payment events on a keyed topic, one of them P7's. */
function Stream() {
  return (
    <div className="art art-stream">
      <div className="lane-strip">{Array.from({ length: 9 }, (_, i) => <i key={i} style={{ animationDelay: `${-i * 0.45}s` }} />)}</div>
      <Win title="payments.v1">
        <div className="rows scroll">
          {[62, 48, 70, 55].map((w, i) => <div key={i} className="row"><code>#</code><Skel w={w} /></div>)}
          <div className="row hot"><code>E7</code><span>key N:A1 · P7</span></div>
          {[58, 66].map((w, i) => <div key={i} className="row"><code>#</code><Skel w={w} /></div>)}
        </div>
      </Win>
    </div>
  )
}

/** B: three systems of record and the ownership rows they disagree about. */
function Tables() {
  return (
    <div className="art art-tables">
      <div className="cyls">
        {['PostgreSQL', 'Oracle', 'Db2'].map((n) => (
          <div key={n} className="cyl"><b /><span>{n}</span></div>
        ))}
      </div>
      <Win title="ownership" className="small">
        <div className="rows">
          <div className="row"><code>AT → BR</code><span>0.80</span></div>
          <div className="row"><code>BR → CO</code><span>0.60</span></div>
          <div className="row"><Skel w={70} /></div>
        </div>
      </Win>
    </div>
  )
}

/** C: Iceberg snapshots of the holdings file, read by Spark. */
function Lake() {
  return (
    <div className="art art-lake">
      <span className="spark">✶</span>
      <div className="layers">
        {[0, 1, 2].map((i) => (
          <div key={i} className="layer" style={{ ['--i' as string]: i }}>
            {Array.from({ length: 4 }, (_, k) => <i key={k} />)}
          </div>
        ))}
      </div>
      <div className="art-tag">H1 · Parquet · Iceberg snapshot</div>
    </div>
  )
}

/** D: two models ranked at the same review budget. */
function Models() {
  return (
    <Win title="top 1% per day" className="art art-models">
      <div className="bars">
        {[['baseline', 46], ['+ graph features', 72], ['PyTorch', 60]].map(([n, h]) => (
          <div key={n} className="b"><i style={{ height: `${h}%` }} /><span>{n}</span></div>
        ))}
      </div>
    </Win>
  )
}

/** E: the analyst's question, answered with citations. */
function Chat() {
  return (
    <div className="art art-chat">
      <span className="orb" />
      <Win title="research assistant">
        <div className="bubble q">Why did Atlas exceed 40% on June 1?</div>
        <div className="bubble a"><Skel w={92} tone /><Skel w={78} tone /><Skel w={55} tone /></div>
        <div className="cites"><span>F1 p.1</span><span>F2 p.2</span><span>H1</span></div>
      </Win>
    </div>
  )
}

/** F: a bad price traced through pipelines to portfolios and reports, checked against entitlements. */
function Lineage() {
  return (
    <div className="art art-lineage">
      <div className="chain">
        {['PX7', 'pipeline', 'FUND1', 'report'].map((n, i) => (
          <div key={n} className={`ln ${i === 0 ? 'bad' : ''}`}><i />{n}</div>
        ))}
      </div>
      <div className="lock"><b className="padlock" /> OpenFGA Check</div>
    </div>
  )
}

/** G: one governed definition, in two versions. */
function Ontology() {
  return (
    <div className="art art-onto">
      <div className="def old"><span>control · v1</span><Skel w={80} /><Skel w={60} /></div>
      <div className="arrow">→</div>
      <div className="def new"><span>control · v2</span><Skel w={80} /><Skel w={40} tone /></div>
    </div>
  )
}

export const ART: Record<string, () => ReactNode> = {
  A: Stream, B: Tables, C: Lake, D: Models, E: Chat, F: Lineage, G: Ontology,
}
