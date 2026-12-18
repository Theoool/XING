import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CollectionJob, PublishJob } from '@/api/publishing'

const api = vi.hoisted(() => ({
  createCollectionJob: vi.fn(),
  updateCollectionJob: vi.fn(),
  deleteCollectionJob: vi.fn(),
}))
vi.mock('@/api/publishing', () => api)

import CollectionJobManager from './CollectionJobManager.vue'

function makeJob(overrides: Partial<PublishJob> = {}): PublishJob {
  return {
    id: 'job-1',
    workspace_id: 'ws-1',
    content_id: 'content-1',
    content_version_number: 1,
    platform_account_id: 'account-1',
    device_id: 'device-1',
    platform: 'WECHAT',
    job_kind: 'WECHAT_DRAFT',
    state: 'PUBLISHED',
    payload: { title: '测试发布', body: '正文' },
    payload_hash: 'hash',
    idempotency_key: 'idem-1',
    submit_policy: 'MANUAL_FINAL',
    approved_at: null,
    publication_id: 'pub-1',
    failure_category: null,
    max_attempts: 3,
    retryable: false,
    scheduled_at: null,
    error_code: null,
    error_message: null,
    enqueued_at: null,
    prepared_at: null,
    finished_at: null,
    created_at: '2026-12-18T10:00:00Z',
    updated_at: '2026-12-18T10:00:00Z',
    ...overrides,
  }
}

function makeCollection(overrides: Partial<CollectionJob> = {}): CollectionJob {
  return {
    id: 'collection-1',
    workspace_id: 'ws-1',
    publication_id: 'pub-1',
    publish_job_id: 'job-1',
    platform_account_id: 'account-1',
    device_id: 'device-1',
    platform: 'WECHAT',
    age_bucket: '1H',
    collection_kind: 'WECHAT_POST_METRICS',
    state: 'SCHEDULED',
    due_at: '2099-01-01T00:00:00Z',
    attempt_count: 0,
    fencing_token: 0,
    result_summary: {},
    error_code: null,
    error_message: null,
    completed_at: null,
    created_at: '2026-12-18T10:00:00Z',
    updated_at: '2026-12-18T10:00:00Z',
    ...overrides,
  }
}

function mountManager(job: PublishJob, collections: CollectionJob[]) {
  return mount(CollectionJobManager, {
    props: { workspaceId: 'ws-1', job, collections },
  })
}

describe('CollectionJobManager', () => {
  beforeEach(() => {
    api.createCollectionJob.mockReset().mockResolvedValue(makeCollection({ age_bucket: '6H' }))
    api.updateCollectionJob.mockReset().mockImplementation(async (_ws, _id, payload) =>
      makeCollection({ ...payload }),
    )
    api.deleteCollectionJob.mockReset().mockResolvedValue(undefined)
  })

  it('creates a missing age bucket with the chosen due time', async () => {
    const wrapper = mountManager(makeJob(), [
      makeCollection({ id: 'c-1', age_bucket: '1H' }),
      makeCollection({ id: 'c-2', age_bucket: '24H' }),
    ])
    const add = wrapper.findAll('button').find((button) => button.text().includes('新增采样'))
    expect(add).toBeTruthy()
    await add!.trigger('click')

    const select = wrapper.find('select')
    expect((select.element as HTMLSelectElement).value).toBe('6H')
    expect(wrapper.text()).toContain('新增采样任务')

    const submit = wrapper.findAll('button').find((button) => button.text().includes('创建采样'))
    await submit!.trigger('click')
    await flushPromises()

    expect(api.createCollectionJob).toHaveBeenCalledWith('ws-1', {
      publication_id: 'pub-1',
      platform_account_id: 'account-1',
      age_bucket: '6H',
      due_at: expect.any(String),
    })
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('reschedules a scheduled collection job', async () => {
    const wrapper = mountManager(makeJob(), [makeCollection()])
    const reschedule = wrapper.findAll('button').find((button) => button.text().includes('改期'))
    await reschedule!.trigger('click')

    const input = wrapper.find('input[type="datetime-local"]')
    await input.setValue('2099-02-03T04:05')
    const save = wrapper.findAll('button').find((button) => button.text().includes('保存改期'))
    await save!.trigger('click')
    await flushPromises()

    expect(api.updateCollectionJob).toHaveBeenCalledWith('ws-1', 'collection-1', {
      due_at: new Date('2099-02-03T04:05').toISOString(),
    })
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('cancels and restores a collection job', async () => {
    const scheduled = mountManager(makeJob(), [makeCollection()])
    const cancel = scheduled.findAll('button').find((button) => button.text() === '取消')
    await cancel!.trigger('click')
    const confirmCancel = scheduled.findAll('button').find((button) => button.text().includes('确认取消'))
    await confirmCancel!.trigger('click')
    await flushPromises()

    expect(api.updateCollectionJob).toHaveBeenCalledWith('ws-1', 'collection-1', {
      state: 'CANCELLED',
    })

    api.updateCollectionJob.mockClear()
    const cancelled = mountManager(makeJob(), [makeCollection({ state: 'CANCELLED' })])
    const restore = cancelled.findAll('button').find((button) => button.text().includes('恢复'))
    await restore!.trigger('click')
    const submitRestore = cancelled.findAll('button').find((button) => button.text().includes('恢复排期'))
    await submitRestore!.trigger('click')
    await flushPromises()

    expect(api.updateCollectionJob).toHaveBeenCalledWith('ws-1', 'collection-1', {
      state: 'SCHEDULED',
      due_at: expect.any(String),
    })
  })

  it('deletes a collection job only after inline confirmation', async () => {
    const wrapper = mountManager(makeJob(), [makeCollection({ state: 'FAILED' })])
    const remove = wrapper.findAll('button').find((button) => button.text().includes('删除'))
    await remove!.trigger('click')
    expect(api.deleteCollectionJob).not.toHaveBeenCalled()

    const confirm = wrapper.findAll('button').find((button) => button.text().includes('确认删除'))
    await confirm!.trigger('click')
    await flushPromises()

    expect(api.deleteCollectionJob).toHaveBeenCalledWith('ws-1', 'collection-1')
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('blocks sampling creation until the job is published on WeChat', () => {
    const wrapper = mountManager(makeJob({ state: 'AWAITING_FINAL_CLICK' }), [])
    expect(wrapper.findAll('button').some((button) => button.text().includes('新增采样'))).toBe(false)
    expect(wrapper.text()).toContain('人工确认发布后')
  })
})
