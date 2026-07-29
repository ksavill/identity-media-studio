import type { TimelineClip } from '../lib/api'

export function bladeClip(
  clips: TimelineClip[],
  clipId: string,
  atFrame: number,
  newId: string,
): TimelineClip[]
export function rippleDeleteClip(clips: TimelineClip[], clipId: string): TimelineClip[]
export function rippleTrimOut(
  clips: TimelineClip[],
  clipId: string,
  newSourceOut: number,
): TimelineClip[]
export function rollBoundary(
  clips: TimelineClip[],
  leftClipId: string,
  deltaFrames: number,
): TimelineClip[]
export function slipClip(
  clips: TimelineClip[],
  clipId: string,
  deltaFrames: number,
): TimelineClip[]
export function slideClip(
  clips: TimelineClip[],
  clipId: string,
  deltaFrames: number,
): TimelineClip[]
export function snapFrame(
  frame: number,
  candidates: number[],
  toleranceFrames: number,
): number
export function moveClip(
  clips: TimelineClip[],
  clipId: string,
  requestedStart: number,
  snap: boolean,
  toleranceFrames?: number,
): TimelineClip[]
export function removeRange(
  clips: TimelineClip[],
  rangeStart: number,
  rangeEnd: number,
  ripple: boolean,
  idFactory: () => string,
): TimelineClip[]
export function muteSpeechRange(
  clips: TimelineClip[],
  rangeStart: number,
  rangeEnd: number,
): TimelineClip[]
