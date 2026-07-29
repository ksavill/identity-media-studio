function intersection(a, b) {
  const start = Math.max(a.start_ms, b.start_ms)
  const end = Math.min(a.end_ms, b.end_ms)
  return end > start ? { start, end } : null
}

export function overlapQaIssues(segments) {
  const ordered = [...segments].sort(
    (a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms,
  )
  const issues = []
  const paired = new Set()
  for (let index = 0; index < ordered.length; index += 1) {
    const segment = ordered[index]
    for (let peerIndex = index + 1; peerIndex < ordered.length; peerIndex += 1) {
      const peer = ordered[peerIndex]
      if (peer.start_ms >= segment.end_ms) break
      const overlap = intersection(segment, peer)
      if (!overlap) continue
      paired.add(segment.eid)
      paired.add(peer.eid)
      const duration = overlap.end - overlap.start
      if (segment.label === peer.label) {
        issues.push({
          kind: 'same_speaker_overlap',
          eids: [segment.eid, peer.eid],
          at_ms: overlap.start,
          detail: `${segment.label}: duplicate concurrent segments overlap ${duration}ms`,
        })
      } else if (
        segment.overlap_status === 'confirmed'
        && peer.overlap_status === 'confirmed'
      ) {
        continue
      } else if (
        segment.overlap_status === 'detected'
        || peer.overlap_status === 'detected'
      ) {
        issues.push({
          kind: 'detected_overlap',
          eids: [segment.eid, peer.eid],
          at_ms: overlap.start,
          detail: `${segment.label} ↔ ${peer.label}: detected speech overlap ${duration}ms needs review`,
        })
      } else {
        issues.push({
          kind: 'unmarked_overlap',
          eids: [segment.eid, peer.eid],
          at_ms: overlap.start,
          detail: `${segment.label} ↔ ${peer.label}: unmarked overlap ${duration}ms`,
        })
      }
    }
  }
  for (const segment of ordered) {
    if (segment.overlap_status === 'none' || paired.has(segment.eid)) continue
    issues.push({
      kind: 'orphan_overlap',
      eids: [segment.eid],
      at_ms: segment.start_ms,
      detail: `${segment.label}: overlap mark has no concurrent speaker`,
    })
  }
  return issues.sort((a, b) => a.at_ms - b.at_ms || a.kind.localeCompare(b.kind))
}

function connectedOverlapIds(segments, eid) {
  const connected = new Set([eid])
  let changed = true
  while (changed) {
    changed = false
    for (const segment of segments) {
      if (!connected.has(segment.eid)) continue
      for (const peer of segments) {
        if (
          peer.label !== segment.label
          && intersection(segment, peer)
          && !connected.has(peer.eid)
        ) {
          connected.add(peer.eid)
          changed = true
        }
      }
    }
  }
  return connected
}

export function setOverlapGroupStatus(segments, eid, status) {
  if (!['none', 'confirmed'].includes(status)) {
    throw new Error('editor overlap status must be none or confirmed')
  }
  const connected = connectedOverlapIds(segments, eid)
  if (connected.size < 2 && status === 'confirmed') return segments
  return segments.map((segment) => (
    connected.has(segment.eid)
      ? {
          ...segment,
          overlap_status: status,
          overlap_confidence: status === 'none' ? null : segment.overlap_confidence,
        }
      : segment
  ))
}

export function duplicateAsOverlap(segments, eid, label, newEid) {
  const source = segments.find((segment) => segment.eid === eid)
  if (!source) return segments
  if (!label || label === source.label) {
    throw new Error('overlapping copy requires a different speaker')
  }
  const confirmedSource = {
    ...source,
    overlap_status: 'confirmed',
  }
  const copy = {
    ...source,
    eid: newEid,
    label,
    text: null,
    confidence: null,
    transcription_confidence: null,
    overlap_status: 'confirmed',
    overlap_confidence: null,
    channel_index: null,
    channel_label: null,
  }
  return [
    ...segments.map((segment) => (
      segment.eid === eid ? confirmedSource : segment
    )),
    copy,
  ].sort((a, b) => a.start_ms - b.start_ms || a.end_ms - b.end_ms)
}
