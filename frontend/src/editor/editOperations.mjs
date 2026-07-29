function clone(value) {
  return structuredClone(value)
}

function start(clip) {
  return Number(clip.timeline_start_frame ?? 0)
}

function sourceIn(clip) {
  return Number(clip.source_start_frame ?? 0)
}

function sourceOut(clip) {
  return Number(clip.source_end_frame ?? 0)
}

function duration(clip) {
  return sourceOut(clip) - sourceIn(clip)
}

function end(clip) {
  return start(clip) + duration(clip)
}

function ordered(clips) {
  return [...clips].sort((left, right) => start(left) - start(right)
    || String(left.id).localeCompare(String(right.id)))
}

function requireClip(clips, clipId) {
  const clip = clips.find((row) => row.id === clipId)
  if (!clip) throw new Error('selected clip is unavailable')
  if (duration(clip) < 1) throw new Error('clip duration must be at least one frame')
  return clip
}

function sourceLimit(clip) {
  const value = clip.metadata?.source_duration_frames
  return Number.isInteger(value) && value > 0 ? value : Number.POSITIVE_INFINITY
}

function validateSourceRange(clip, nextIn, nextOut) {
  if (!Number.isInteger(nextIn) || !Number.isInteger(nextOut) || nextIn < 0 || nextOut <= nextIn) {
    throw new Error('edit would create an invalid source range')
  }
  if (nextOut > sourceLimit(clip)) {
    throw new Error('edit would extend beyond the known source duration')
  }
}

function assertNoOverlaps(clips) {
  const rows = ordered(clips)
  for (let index = 1; index < rows.length; index += 1) {
    if (start(rows[index]) < end(rows[index - 1])) {
      throw new Error('edit would overlap primary-track clips')
    }
  }
}

function withEditMetadata(clip, operation) {
  const history = Array.isArray(clip.metadata?.edit_operations)
    ? clip.metadata.edit_operations
    : []
  clip.metadata = {
    ...(clip.metadata ?? {}),
    edit_operations: [...history, operation].slice(-100),
  }
  return clip
}

export function bladeClip(clips, clipId, atFrame, newId) {
  const rows = clone(clips)
  const clip = requireClip(rows, clipId)
  if (!Number.isInteger(atFrame) || atFrame <= start(clip) || atFrame >= end(clip)) {
    throw new Error('blade frame must be inside the selected clip')
  }
  const offset = atFrame - start(clip)
  const splitSourceFrame = sourceIn(clip) + offset
  const right = clone(clip)
  right.id = newId
  right.name = `${clip.name} · right`
  right.source_start_frame = splitSourceFrame
  right.timeline_start_frame = atFrame
  right.transition_in = { type: 'cut', duration_ms: 0 }
  withEditMetadata(right, { type: 'blade', at_frame: atFrame, side: 'right' })
  clip.name = `${clip.name} · left`
  clip.source_end_frame = splitSourceFrame
  clip.transition_out = { type: 'cut', duration_ms: 0 }
  withEditMetadata(clip, { type: 'blade', at_frame: atFrame, side: 'left' })
  rows.push(right)
  assertNoOverlaps(rows)
  return ordered(rows)
}

export function rippleDeleteClip(clips, clipId) {
  const selected = requireClip(clips, clipId)
  const selectedStart = start(selected)
  const selectedEnd = end(selected)
  const shift = duration(selected)
  const rows = clone(clips)
    .filter((clip) => clip.id !== clipId)
    .map((clip) => {
      if (start(clip) >= selectedEnd) {
        clip.timeline_start_frame = start(clip) - shift
        withEditMetadata(clip, {
          type: 'ripple_delete_shift',
          deleted_clip_id: clipId,
          delta_frames: -shift,
        })
      }
      return clip
    })
  if (rows.some((clip) => start(clip) > selectedStart && start(clip) < selectedEnd)) {
    throw new Error('ripple delete requires a non-overlapping primary track')
  }
  assertNoOverlaps(rows)
  return ordered(rows)
}

export function rippleTrimOut(clips, clipId, newSourceOut) {
  const rows = clone(clips)
  const clip = requireClip(rows, clipId)
  validateSourceRange(clip, sourceIn(clip), newSourceOut)
  const oldEnd = end(clip)
  const delta = newSourceOut - sourceOut(clip)
  clip.source_end_frame = newSourceOut
  withEditMetadata(clip, { type: 'ripple_trim_out', delta_frames: delta })
  for (const row of rows) {
    if (row.id !== clip.id && start(row) >= oldEnd) {
      row.timeline_start_frame = start(row) + delta
      if (start(row) < 0) throw new Error('ripple trim would move a clip before frame zero')
    }
  }
  assertNoOverlaps(rows)
  return ordered(rows)
}

export function rollBoundary(clips, leftClipId, deltaFrames) {
  if (!Number.isInteger(deltaFrames) || deltaFrames === 0) return clone(clips)
  const rows = ordered(clone(clips))
  const leftIndex = rows.findIndex((clip) => clip.id === leftClipId)
  if (leftIndex < 0 || leftIndex === rows.length - 1) {
    throw new Error('roll requires a following clip')
  }
  const left = rows[leftIndex]
  const right = rows[leftIndex + 1]
  if (end(left) !== start(right)) {
    throw new Error('roll requires adjacent clips without a gap')
  }
  const nextLeftOut = sourceOut(left) + deltaFrames
  const nextRightIn = sourceIn(right) + deltaFrames
  validateSourceRange(left, sourceIn(left), nextLeftOut)
  validateSourceRange(right, nextRightIn, sourceOut(right))
  left.source_end_frame = nextLeftOut
  right.source_start_frame = nextRightIn
  right.timeline_start_frame = start(right) + deltaFrames
  withEditMetadata(left, { type: 'roll', delta_frames: deltaFrames, side: 'left' })
  withEditMetadata(right, { type: 'roll', delta_frames: deltaFrames, side: 'right' })
  assertNoOverlaps(rows)
  return rows
}

export function slipClip(clips, clipId, deltaFrames) {
  if (!Number.isInteger(deltaFrames) || deltaFrames === 0) return clone(clips)
  const rows = clone(clips)
  const clip = requireClip(rows, clipId)
  const nextIn = sourceIn(clip) + deltaFrames
  const nextOut = sourceOut(clip) + deltaFrames
  validateSourceRange(clip, nextIn, nextOut)
  clip.source_start_frame = nextIn
  clip.source_end_frame = nextOut
  withEditMetadata(clip, { type: 'slip', delta_frames: deltaFrames })
  return ordered(rows)
}

export function slideClip(clips, clipId, deltaFrames) {
  if (!Number.isInteger(deltaFrames) || deltaFrames === 0) return clone(clips)
  const rows = ordered(clone(clips))
  const index = rows.findIndex((clip) => clip.id === clipId)
  if (index <= 0 || index >= rows.length - 1) {
    throw new Error('slide requires adjacent clips on both sides')
  }
  const left = rows[index - 1]
  const selected = rows[index]
  const right = rows[index + 1]
  if (end(left) !== start(selected) || end(selected) !== start(right)) {
    throw new Error('slide requires three contiguous clips')
  }
  const nextLeftOut = sourceOut(left) + deltaFrames
  const nextRightIn = sourceIn(right) + deltaFrames
  validateSourceRange(left, sourceIn(left), nextLeftOut)
  validateSourceRange(right, nextRightIn, sourceOut(right))
  left.source_end_frame = nextLeftOut
  selected.timeline_start_frame = start(selected) + deltaFrames
  right.source_start_frame = nextRightIn
  right.timeline_start_frame = start(right) + deltaFrames
  if (start(selected) < 0) throw new Error('slide would move the clip before frame zero')
  withEditMetadata(left, { type: 'slide_neighbor', delta_frames: deltaFrames, side: 'left' })
  withEditMetadata(selected, { type: 'slide', delta_frames: deltaFrames })
  withEditMetadata(right, { type: 'slide_neighbor', delta_frames: deltaFrames, side: 'right' })
  assertNoOverlaps(rows)
  return rows
}

export function snapFrame(frame, candidates, toleranceFrames) {
  if (!Number.isInteger(frame) || frame < 0) throw new Error('frame must be non-negative')
  if (!Number.isInteger(toleranceFrames) || toleranceFrames < 0) {
    throw new Error('snap tolerance must be non-negative')
  }
  const nearest = candidates
    .filter((candidate) => Number.isInteger(candidate) && candidate >= 0)
    .map((candidate) => ({ candidate, distance: Math.abs(candidate - frame) }))
    .sort((left, right) => left.distance - right.distance || left.candidate - right.candidate)[0]
  return nearest && nearest.distance <= toleranceFrames ? nearest.candidate : frame
}

export function moveClip(clips, clipId, requestedStart, snap, toleranceFrames = 5) {
  const rows = clone(clips)
  const clip = requireClip(rows, clipId)
  const candidates = rows
    .filter((row) => row.id !== clipId)
    .flatMap((row) => [start(row), end(row)])
  const nextStart = snap
    ? snapFrame(requestedStart, [0, ...candidates], toleranceFrames)
    : requestedStart
  if (!Number.isInteger(nextStart) || nextStart < 0) {
    throw new Error('timeline start must be a non-negative frame')
  }
  clip.timeline_start_frame = nextStart
  withEditMetadata(clip, {
    type: 'move',
    requested_start_frame: requestedStart,
    applied_start_frame: nextStart,
    snap,
  })
  assertNoOverlaps(rows)
  return ordered(rows)
}

export function removeRange(clips, rangeStart, rangeEnd, ripple, idFactory) {
  if (
    !Number.isInteger(rangeStart)
    || !Number.isInteger(rangeEnd)
    || rangeStart < 0
    || rangeEnd <= rangeStart
  ) {
    throw new Error('range out must be after range in')
  }
  const removedFrames = rangeEnd - rangeStart
  const result = []
  for (const source of ordered(clone(clips))) {
    const clipStart = start(source)
    const clipEnd = end(source)
    if (clipEnd <= rangeStart) {
      result.push(source)
      continue
    }
    if (clipStart >= rangeEnd) {
      if (ripple) source.timeline_start_frame = clipStart - removedFrames
      result.push(source)
      continue
    }
    if (clipStart < rangeStart) {
      const left = clone(source)
      left.source_end_frame = sourceIn(source) + (rangeStart - clipStart)
      withEditMetadata(left, {
        type: ripple ? 'extract_range' : 'lift_range',
        side: 'before',
        range_start_frame: rangeStart,
        range_end_frame: rangeEnd,
      })
      result.push(left)
    }
    if (clipEnd > rangeEnd) {
      const right = clone(source)
      right.id = idFactory()
      right.name = `${source.name} · after range`
      right.source_start_frame = sourceIn(source) + (rangeEnd - clipStart)
      right.timeline_start_frame = ripple ? rangeStart : rangeEnd
      right.transition_in = { type: 'cut', duration_ms: 0 }
      withEditMetadata(right, {
        type: ripple ? 'extract_range' : 'lift_range',
        side: 'after',
        range_start_frame: rangeStart,
        range_end_frame: rangeEnd,
      })
      result.push(right)
    }
  }
  assertNoOverlaps(result)
  return ordered(result)
}

export function muteSpeechRange(clips, rangeStart, rangeEnd) {
  if (
    !Number.isInteger(rangeStart)
    || !Number.isInteger(rangeEnd)
    || rangeStart < 0
    || rangeEnd <= rangeStart
  ) {
    throw new Error('speech-mute range out must be after range in')
  }
  let changed = false
  const result = ordered(clone(clips)).map((clip) => {
    const overlapStart = Math.max(rangeStart, start(clip))
    const overlapEnd = Math.min(rangeEnd, end(clip))
    if (overlapEnd <= overlapStart || clip.enabled === false) return clip
    changed = true
    const requested = {
      start: sourceIn(clip) + overlapStart - start(clip),
      end: sourceIn(clip) + overlapEnd - start(clip),
    }
    const retained = []
    const intervals = [requested]
    for (const effect of clip.effects ?? []) {
      if (effect.type === 'speech_mute' && effect.enabled !== false) {
        intervals.push({
          start: Number(effect.parameters?.source_start_frame),
          end: Number(effect.parameters?.source_end_frame),
        })
      } else {
        retained.push(effect)
      }
    }
    intervals.sort((left, right) => left.start - right.start || left.end - right.end)
    const merged = []
    for (const interval of intervals) {
      if (
        !Number.isInteger(interval.start)
        || !Number.isInteger(interval.end)
        || interval.start < 0
        || interval.end <= interval.start
      ) {
        throw new Error('existing speech-mute effect has an invalid source range')
      }
      const previous = merged.at(-1)
      if (previous && interval.start <= previous.end) {
        previous.end = Math.max(previous.end, interval.end)
      } else {
        merged.push({ ...interval })
      }
    }
    clip.effects = [
      ...retained,
      ...merged.map((interval) => ({
        type: 'speech_mute',
        enabled: true,
        parameters: {
          source_start_frame: interval.start,
          source_end_frame: interval.end,
        },
      })),
    ]
    if (clip.effects.length > 16) {
      throw new Error('speech muting would exceed the 16-effect clip limit')
    }
    withEditMetadata(clip, {
      type: 'speech_mute',
      timeline_start_frame: overlapStart,
      timeline_end_frame: overlapEnd,
      source_start_frame: requested.start,
      source_end_frame: requested.end,
    })
    return clip
  })
  if (!changed) throw new Error('speech-mute range does not overlap an enabled clip')
  return result
}
