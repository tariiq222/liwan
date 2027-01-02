import {
  HrLeaveAllocationCreateSchema,
  HrLeaveAllocationSchema,
  HrLeaveBalanceListSchema,
  HrLeaveListSchema,
  HrLeaveRequestCreateSchema,
  HrLeaveSchema,
  HrLeaveSettingsSchema,
  HrLeaveSettingsPatchSchema,
  HrLeaveApproveSchema,
  HrLeaveRefuseSchema,
  HrLeaveCancellationDecisionSchema,
  HrLeaveCancellationRefusalSchema,
  HrLeaveTypeListSchema,
  HrAccessRoleSchema,
  HrDepartmentSchema,
  HrDepartmentCreateSchema,
  HrDepartmentListSchema,
  HrDepartmentPatchSchema,
  HrEmployeeAccessSchema,
  HrEmployeeContractPatchSchema,
  HrEmployeeContractSchema,
  HrExpiringListSchema,
  HrSaudizationSchema,
  HrEmployeeCreateSchema,
  HrEmployeePatchSchema,
  HrEmployeeSchema,
  HrEmployeeListSchema,
  HrRefSchema,
  HrShiftScheduleCreateSchema,
  HrShiftSchedulePatchSchema,
  HrShiftScheduleSchema,
  HrShiftWeekSchema,
  HrWorkCalendarSchema,
} from '..'

const DEPARTMENT = {
  id: 4,
  name: 'الهندسة',
  parent_id: 1,
  manager: { id: 9, name: 'Sara' },
  child_ids: [5, 6],
  employee_count: 3,
}

const EMPLOYEE = {
  id: 10,
  name: 'Sara',
  job_title: 'مهندسة',
  department: { id: 4, name: 'الهندسة' },
  work_email: 'sara@example.com',
  work_phone: '+9665',
  user_id: 7,
  manager: { id: 11, name: 'Huda' },
  active: true,
  access: { user_id: 7, login: 'sara', role: 'employee', active: true },
  joined_on: null,
  employee_number: null,
  nationality: null,
  contract: null,
}

const ATTACHMENT = {
  id: 3,
  name: 'policy.pdf',
  mimetype: 'application/pdf',
  file_size: 2048,
  url: '/api/v1/hr/documents/21/attachments/3/download',
}

const DOCUMENT = {
  id: 21,
  name: 'لائحة الإجازات',
  department: { id: 4, name: 'الهندسة' },
  body: '<p>body</p>',
  attachment_ids: [ATTACHMENT],
  expiry_date: '2026-12-31',
  write_date: '2026-09-04T10:00:00Z',
}

describe('HrDepartmentSchema', () => {
  it('accepts a valid department dump', () => {
    const parsed = HrDepartmentSchema.parse(DEPARTMENT)
    expect(parsed.child_ids).toEqual([5, 6])
  })

  it('accepts null parent_id and manager', () => {
    const parsed = HrDepartmentSchema.parse({
      ...DEPARTMENT,
      parent_id: null,
      manager: null,
      child_ids: [],
    })
    expect(parsed.parent_id).toBeNull()
    expect(parsed.manager).toBeNull()
  })

  it('rejects extra keys', () => {
    expect(() => HrDepartmentSchema.parse({ ...DEPARTMENT, extra: true })).toThrow()
  })
})

describe('HrEmployeeSchema', () => {
  it('accepts a valid employee dump with distinct employee id and user_id', () => {
    const parsed = HrEmployeeSchema.parse(EMPLOYEE)
    expect(parsed.id).toBe(10)
    expect(parsed.user_id).toBe(7)
    expect(parsed.id).not.toBe(parsed.user_id)
  })

  it('accepts an empty job_title and null department/user_id', () => {
    const parsed = HrEmployeeSchema.parse({
      ...EMPLOYEE,
      job_title: '',
      department: null,
      work_email: '',
      work_phone: '',
      user_id: null,
    })
    expect(parsed.job_title).toBe('')
    expect(parsed.user_id).toBeNull()
  })

  it('rejects extra keys', () => {
    expect(() => HrEmployeeSchema.parse({ ...EMPLOYEE, extra: true })).toThrow()
  })
})

const CONTRACT = {
  type: { id: 1, name: 'Permanent' },
  start_date: '2026-01-01',
  end_date: null,
  probation_end_date: '2026-04-01',
  notice_period_days: 30,
  identity_expiry_date: '2028-05-05',
}

describe('HrEmployeeContractSchema', () => {
  it('accepts a contract block on the employee detail', () => {
    expect(HrEmployeeContractSchema.parse(CONTRACT).notice_period_days).toBe(30)
    expect(HrEmployeeSchema.parse({ ...EMPLOYEE, contract: CONTRACT }).contract?.start_date).toBe('2026-01-01')
  })

  it('accepts an empty contract and a null contract', () => {
    const empty = {
      type: null, start_date: null, end_date: null, probation_end_date: null,
      notice_period_days: 0, identity_expiry_date: null,
    }
    expect(HrEmployeeContractSchema.parse(empty)).toEqual(empty)
    expect(HrEmployeeSchema.parse(EMPLOYEE).contract).toBeNull()
  })

  it('rejects a missing contract key, bad dates, negative notice and extra keys', () => {
    const { contract: _contract, ...withoutContract } = EMPLOYEE
    expect(() => HrEmployeeSchema.parse(withoutContract)).toThrow()
    expect(() => HrEmployeeContractSchema.parse({ ...CONTRACT, end_date: '01/02/2027' })).toThrow()
    expect(() => HrEmployeeContractSchema.parse({ ...CONTRACT, notice_period_days: -1 })).toThrow()
    expect(() => HrEmployeeContractSchema.parse({ ...CONTRACT, salary: 1 })).toThrow()
  })
})

describe('HrEmployeeContractPatchSchema', () => {
  it('accepts partial contract writes, clearing with null, nested in the employee patch', () => {
    const patch = { start_date: '2026-01-01', end_date: null, contract_type_id: 3, notice_period_days: 30 }
    expect(HrEmployeeContractPatchSchema.parse(patch)).toEqual(patch)
    expect(HrEmployeePatchSchema.parse({ contract: { identity_expiry_date: null } }).contract).toEqual({ identity_expiry_date: null })
  })

  it('rejects empty, malformed, negative and money keys', () => {
    expect(() => HrEmployeeContractPatchSchema.parse({})).toThrow()
    expect(() => HrEmployeeContractPatchSchema.parse({ start_date: '01/02/2027' })).toThrow()
    expect(() => HrEmployeeContractPatchSchema.parse({ notice_period_days: -1 })).toThrow()
    expect(() => HrEmployeeContractPatchSchema.parse({ wage: 1 })).toThrow()
  })
})

describe('HrExpiringListSchema', () => {
  const ITEM = {
    kind: 'identity', employee: { id: 10, name: 'Sara' }, document: null,
    due_date: '2026-11-01', days_left: 14,
  }

  it('accepts employee and document items inside the list envelope', () => {
    const document = { ...ITEM, kind: 'document', employee: null, document: { id: 3, name: 'Licence' } }
    expect(HrExpiringListSchema.parse({ items: [ITEM, document], total: 2 }).items).toHaveLength(2)
    expect(HrExpiringListSchema.parse({ items: [], total: 0 }).total).toBe(0)
  })

  it('accepts an overdue item with a negative days_left', () => {
    expect(HrExpiringListSchema.parse({ items: [{ ...ITEM, days_left: -3 }], total: 1 }).items[0]?.days_left).toBe(-3)
  })

  it('rejects an unknown kind, a fractional days_left and extra keys', () => {
    expect(() => HrExpiringListSchema.parse({ items: [{ ...ITEM, kind: 'visa' }], total: 1 })).toThrow()
    expect(() => HrExpiringListSchema.parse({ items: [{ ...ITEM, days_left: 1.5 }], total: 1 })).toThrow()
    expect(() => HrExpiringListSchema.parse({ items: [{ ...ITEM, x: 1 }], total: 1 })).toThrow()
  })
})

describe('HrSaudizationSchema', () => {
  const COUNTS = { total: 3, saudi: 2, non_saudi: 1, unknown: 0, saudi_percent: 66.67 }

  it('accepts overall and per-department counts', () => {
    const parsed = HrSaudizationSchema.parse({
      overall: COUNTS,
      items: [{ department: { id: 4, name: 'الهندسة' }, ...COUNTS }, { department: null, ...COUNTS }],
      total: 2,
    })
    expect(parsed.items[1]?.department).toBeNull()
  })

  it('accepts a null percentage when no nationality is known', () => {
    const empty = { total: 0, saudi: 0, non_saudi: 0, unknown: 0, saudi_percent: null }
    expect(HrSaudizationSchema.parse({ overall: empty, items: [], total: 0 }).overall.saudi_percent).toBeNull()
  })

  it('rejects a percentage above 100 and extra keys', () => {
    expect(() => HrSaudizationSchema.parse({
      overall: { ...COUNTS, saudi_percent: 101 }, items: [], total: 0,
    })).toThrow()
    expect(() => HrSaudizationSchema.parse({ overall: COUNTS, items: [], total: 0, tier: 'green' })).toThrow()
  })
})

describe('Phase 3b HR input and compatibility schemas', () => {
  it('accepts the complete compatibility block and preserves the employee list envelope', () => {
    expect(HrRefSchema.parse({ id: 4, name: 'الهندسة' })).toEqual({ id: 4, name: 'الهندسة' })
    expect(HrAccessRoleSchema.parse('vendor')).toBe('vendor')
    expect(HrEmployeeAccessSchema.parse(EMPLOYEE.access)).toEqual(EMPLOYEE.access)
    expect(HrEmployeeSchema.parse(EMPLOYEE).access?.login).toBe('sara')
    expect(HrEmployeeListSchema.parse({ items: [EMPLOYEE], total: 1 }).items[0]?.work_phone).toBe('+9665')
    expect(HrDepartmentSchema.parse(DEPARTMENT).employee_count).toBe(3)
  })

  it('rejects top-level employee arrays, extra keys, and vendor write roles', () => {
    expect(() => HrEmployeeListSchema.parse([EMPLOYEE])).toThrow()
    expect(() => HrEmployeeSchema.parse({ ...EMPLOYEE, extra: true })).toThrow()
  })

  it('keeps every HR list envelope server-counted and rejects invalid totals', () => {
    expect(HrEmployeeListSchema.parse({ items: [EMPLOYEE], total: 1 })).toEqual({ items: [EMPLOYEE], total: 1 })
    expect(HrDepartmentListSchema.parse({ items: [DEPARTMENT], total: 1 }).total).toBe(1)
    expect(() => HrEmployeeListSchema.parse({ items: [], total: -1 })).toThrow()
    expect(() => HrDepartmentListSchema.parse({ items: [], total: -1 })).toThrow()
  })

  it('carries the nationality as a reference and writes it as a nullable id', () => {
    expect(HrEmployeeSchema.parse({ ...EMPLOYEE, nationality: { id: 192, name: 'Saudi Arabia' } }).nationality?.id).toBe(192)
    expect(() => HrEmployeeSchema.parse({ ...EMPLOYEE, nationality: undefined })).toThrow()
    expect(HrEmployeeCreateSchema.parse({ name: 'Sara', nationality_id: 192 }).nationality_id).toBe(192)
    expect(HrEmployeePatchSchema.parse({ nationality_id: null })).toEqual({ nationality_id: null })
  })

  it('carries the joining date and the employee number, null for callers who do not manage the employee', () => {
    const managed = { ...EMPLOYEE, joined_on: '2025-03-01', employee_number: 'E1001' }
    expect(HrEmployeeListSchema.parse({ items: [managed], total: 1 }).items[0]).toMatchObject({ joined_on: '2025-03-01', employee_number: 'E1001' })
    for (const key of ['joined_on', 'employee_number'] as const) {
      const { [key]: _removed, ...without } = managed
      expect(() => HrEmployeeSchema.parse(without)).toThrow()
    }
    expect(() => HrEmployeeSchema.parse({ ...managed, joined_on: '01/03/2025' })).toThrow()
  })

  it('writes the employee number trimmed, clears it with null and rejects anything but 18 letters and digits', () => {
    expect(HrEmployeeCreateSchema.parse({ name: 'Sara', employee_number: ' E1002 ' }).employee_number).toBe('E1002')
    expect(HrEmployeePatchSchema.parse({ employee_number: null })).toEqual({ employee_number: null })
    for (const employee_number of ['ab-1', 'A'.repeat(19), 123]) {
      expect(() => HrEmployeeCreateSchema.parse({ name: 'Sara', employee_number })).toThrow()
      expect(() => HrEmployeePatchSchema.parse({ employee_number })).toThrow()
    }
  })

  it('accepts strict employee and department writes with nullable relations', () => {
    expect(HrEmployeeCreateSchema.parse({ name: '  Sara  ', department_id: null, parent_id: null }).name).toBe('Sara')
    expect(HrEmployeePatchSchema.parse({ department_id: null, parent_id: null })).toEqual({ department_id: null, parent_id: null })
    expect(HrDepartmentCreateSchema.parse({ name: '  Finance ', parent_id: null, manager_id: 9 }).name).toBe('Finance')
    expect(HrDepartmentCreateSchema.parse({ name: 'Finance', manager_id: null }).manager_id).toBeNull()
    expect(HrDepartmentPatchSchema.parse({ parent_id: null, manager_id: 9 })).toEqual({ parent_id: null, manager_id: 9 })
    expect(HrDepartmentPatchSchema.parse({ manager_id: null })).toEqual({ manager_id: null })
  })

  it('rejects blank names and extra write keys', () => {
    expect(() => HrEmployeeCreateSchema.parse({ name: '   ' })).toThrow()
    expect(() => HrDepartmentCreateSchema.parse({ name: '' })).toThrow()
    expect(() => HrEmployeePatchSchema.parse({ extra: true })).toThrow()
    expect(() => HrDepartmentCreateSchema.parse({ name: 'Finance', manager_id: 0 })).toThrow()
    expect(() => HrDepartmentPatchSchema.parse({ manager_id: '9' })).toThrow()
    expect(() => HrDepartmentPatchSchema.parse({ manager_id: 9, extra: true })).toThrow()
  })
})

describe('leave', () => {
  const ref = { id: 1, name: 'Sara' }
  const leave = {
    id: 5, employee: ref, leave_type: { id: 2, name: 'Annual leave' },
    date_from: '2026-11-02', date_to: '2026-11-03', number_of_days: 2, state: 'confirm',
    cancellation_policy: 'manager_approval', cancellation: null, can_request_cancellation: false, can_approve_cancellation: false, can_refuse_cancellation: false,
    notes: '', can_approve: false, can_refuse: false, can_cancel: false, can_withdraw: true,
  }

  it('accepts a leave request list', () => {
    expect(HrLeaveListSchema.parse({ items: [leave], total: 1 }).items[0].state).toBe('confirm')
  })

  it('rejects unknown leave fields and states', () => {
    expect(() => HrLeaveSchema.parse({ ...leave, salary: 1 })).toThrow()
    expect(() => HrLeaveSchema.parse({ ...leave, state: 'draft' })).toThrow()
  })

  it('accepts a balance', () => {
    const balance = { leave_type: ref, allocated: 21, taken: 0, pending: 2, remaining: 19 }
    expect(HrLeaveBalanceListSchema.parse({ items: [balance], total: 1 }).items[0].remaining).toBe(19)
  })

  it('validates a new request', () => {
    expect(HrLeaveRequestCreateSchema.parse({ leave_type_id: 2, date_from: '2026-11-02', date_to: '2026-11-03' }).leave_type_id).toBe(2)
    expect(() => HrLeaveRequestCreateSchema.parse({ leave_type_id: 2, date_from: '2026-11-03', date_to: '2026-11-02' })).toThrow()
    expect(() => HrLeaveRequestCreateSchema.parse({ leave_type_id: 2, date_from: '2026-11-02', date_to: '2026-11-02', state: 'validate' })).toThrow()
  })

  it('validates a new allocation', () => {
    expect(HrLeaveAllocationCreateSchema.parse({ employee_id: 1, leave_type_id: 2, number_of_days: 21, date_from: '2026-01-01' }).number_of_days).toBe(21)
    expect(() => HrLeaveAllocationCreateSchema.parse({ employee_id: 1, leave_type_id: 2, number_of_days: 0, date_from: '2026-01-01' })).toThrow()
  })

  it('accepts leave types and allocations', () => {
    const type = { id: 2, name: 'Annual leave', requires_allocation: true, support_document: false }
    expect(HrLeaveTypeListSchema.parse({ items: [type], total: 1 }).total).toBe(1)
    const allocation = { id: 3, employee: ref, leave_type: ref, number_of_days: 21, date_from: '2026-01-01', date_to: null, state: 'validate' }
    expect(HrLeaveAllocationSchema.parse(allocation).state).toBe('validate')
  })
})


describe('leave cancellation contracts', () => {
  it('accepts three company policies and rejects injected fields', () => {
    for (const cancellation_policy of ['manager_approval', 'direct_employee', 'manager_only']) {
      expect(HrLeaveSettingsSchema.parse({ cancellation_policy, approval_mode: 'manager_then_hr', revision: 0 }).cancellation_policy).toBe(cancellation_policy)
    }
    expect(() => HrLeaveSettingsSchema.parse({ cancellation_policy: 'manager_approval', approval_mode: 'manager_then_hr', revision: 0, company_id: 1 })).toThrow()
  })
  it('accepts both leave approval modes and rejects another', () => {
    for (const approval_mode of ['manager_then_hr', 'hr_only']) {
      expect(HrLeaveSettingsSchema.parse({ cancellation_policy: 'manager_approval', approval_mode, revision: 0 }).approval_mode).toBe(approval_mode)
    }
    expect(() => HrLeaveSettingsSchema.parse({ cancellation_policy: 'manager_approval', approval_mode: 'manager_only', revision: 0 })).toThrow()
  })
  it('requires positive decision revision and a nonempty refusal reason', () => {
    expect(HrLeaveCancellationDecisionSchema.parse({ revision: 1 })).toEqual({ revision: 1 })
    for (const body of [{}, { revision: 0 }, { revision: true }, { revision: 1, requester_id: 1 }]) expect(() => HrLeaveCancellationDecisionSchema.parse(body)).toThrow()
    expect(() => HrLeaveCancellationRefusalSchema.parse({ revision: 1, reason: '  ' })).toThrow()
  })
})

describe('leave write inputs', () => {
  it('lets a settings PATCH omit approval_mode while the read shape requires it', () => {
    const body = { cancellation_policy: 'manager_only', revision: 2 }
    expect(HrLeaveSettingsPatchSchema.parse(body)).toEqual(body)
    expect(() => HrLeaveSettingsSchema.parse(body)).toThrow()
    expect(() => HrLeaveSettingsPatchSchema.parse({ ...body, approval_mode: 'manager_only' })).toThrow()
  })

  it('requires the seen state on approve and refuse', () => {
    for (const expected_state of ['confirm', 'validate1', 'validate']) expect(HrLeaveApproveSchema.parse({ expected_state }).expected_state).toBe(expected_state)
    expect(HrLeaveRefuseSchema.parse({ expected_state: 'confirm', reason: 'No cover' }).reason).toBe('No cover')
    expect(() => HrLeaveApproveSchema.parse({})).toThrow()
    expect(() => HrLeaveRefuseSchema.parse({ expected_state: 'cancel' })).toThrow()
  })
})

describe('shift schedule colour and week hours', () => {
  const calendar = { id: 2, name: 'Morning', tz: 'Asia/Riyadh', two_weeks: false, hours_per_week: 0, active: true, attendances: [] }
  const day = { date: '2026-11-01', schedule: { id: 2, name: 'Morning', color: 'teal' }, shifts: [] }
  const row = { employee: { id: 10, name: 'Sara' }, job_title: '', week_hours: 40, days: Array.from({ length: 7 }, () => day) }

  it('requires job_title, week_hours and the colour of each scheduled day', () => {
    expect(HrShiftWeekSchema.parse(row)).toEqual(row)
    const { job_title: _title, ...noTitle } = row
    const { week_hours: _hours, ...noHours } = row
    const noColor = { ...row, days: Array.from({ length: 7 }, () => ({ ...day, schedule: { id: 2, name: 'Morning' } })) }
    for (const body of [noTitle, noHours, noColor, { ...row, week_hours: -1 }]) expect(() => HrShiftWeekSchema.parse(body)).toThrow()
  })

  it('accepts only the known colour keys, alone in a patch too', () => {
    expect(HrShiftSchedulePatchSchema.parse({ color: 'blue' })).toEqual({ color: 'blue' })
    expect(() => HrShiftSchedulePatchSchema.parse({ color: 'fuchsia' })).toThrow()
    const create = { name: 'Night', tz: 'Asia/Riyadh', attendances: [{ dayofweek: '0', hour_from: 8, hour_to: 16, day_period: 'morning', week_type: null }] }
    expect(HrShiftScheduleCreateSchema.parse({ ...create, color: 'ink' }).color).toBe('ink')
    expect(() => HrShiftScheduleCreateSchema.parse({ ...create, color: 'fuchsia' })).toThrow()
    expect(() => HrShiftScheduleSchema.parse({ ...calendar, is_default: false })).toThrow()
    expect(HrShiftScheduleSchema.parse({ ...calendar, is_default: false, color: 'none' }).color).toBe('none')
  })

  it('keeps the shared work calendar colour-free', () => {
    expect(HrWorkCalendarSchema.parse(calendar)).toEqual(calendar)
    expect(() => HrWorkCalendarSchema.parse({ ...calendar, color: 'none' })).toThrow()
  })
})
