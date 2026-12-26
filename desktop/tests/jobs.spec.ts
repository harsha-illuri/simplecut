import { expect, test } from '@playwright/test'
import { fraction } from '../src/shared/jobs'
import type { Job, Stage } from '../src/shared/types'

const stage = (state: Stage['state'], done: number | null = null, total: number | null = null): Stage =>
  ({ name: 'x', state, done, total, started: null, finished: null, summary: null })
const job = (...stages: Stage[]): Job =>
  ({ id: 1, kind: 'render', target: 'p', state: 'running', not_before: 0, created: 0, started: 0, finished: null, stages, error: null })

test('a step that had nothing to do is not counted as progress', () => {
  expect(fraction(job(stage('done'), stage('running', 0, 100)))).toBe(0)
  expect(fraction(job(stage('done'), stage('running', 19, 100)))).toBe(0.19)
  expect(fraction(job(stage('done'), stage('running')))).toBe(0)
})

test('steps that did work count, and a finished job is whole', () => {
  expect(fraction(job(stage('done', 5, 5), stage('running', 1, 2)))).toBe(0.75)
  expect(fraction(job(stage('done'), stage('done')))).toBe(1)
  expect(fraction(job())).toBe(0)
})
