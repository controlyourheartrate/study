// Mirrors backend app/schemas.py — the server composes everything.

export type OverrideStatus =
  | 'active' | 'expired' | 'cancelled' | 'superseded' | 'revert_failed' | 'failed'
export type CommandStatus = 'pending' | 'retrying' | 'confirmed' | 'failed'

export interface OverrideInfo {
  id: number
  kind: 'climate_hold' | 'sleep_target' | 'evening'
  target: string
  label: string
  payload: Record<string, unknown>
  issued_by: string
  issued_at: string
  expires_at: string
  status: OverrideStatus
  command_status: CommandStatus | null
  command_attempts: number
}

export interface OverrideEventOut {
  at: string
  event: string
  detail: Record<string, unknown>
}

export interface OverrideRecord extends OverrideInfo {
  completed_at: string | null
  last_error: string | null
  events: OverrideEventOut[]
}

export interface LightView {
  entity_id: string
  name: string
  on: boolean
  brightness_pct: number | null
}

export interface SchedulePoint {
  at: string
  temp: number
}

export interface ClimateView {
  available: boolean
  mode: string | null
  hvac_action: string | null
  current_f: number | null
  target_f: number | null
  scheduled_f: number | null
  schedule: SchedulePoint[]
  away: boolean
  hold: OverrideInfo | null
}

export interface SleepSideView {
  key: string
  label: string
  available: boolean
  current_f: number | null
  target_f: number | null
  scheduled_f: number | null
  water_low: boolean
  schedule: SchedulePoint[]
  override: OverrideInfo | null
}

export interface PersonView {
  name: string
  home: boolean
}

export interface EveningView {
  phase: string
  mode: string
  sunset: string | null
  cutoff: string | null
  sleep_target: string | null
  progress_pct: number
  override: OverrideInfo | null
}

export interface SubsystemView {
  key: string
  label: string
  status: 'ok' | 'unavailable' | 'unknown'
  detail: string
}

export interface SystemView {
  ha_connected: boolean
  subsystems: SubsystemView[]
  pi_cpu_pct: number | null
  pi_mem_pct: number | null
  pi_temp_c: number | null
  last_backup: string | null
  revert_alerts: number
}

export interface HouseState {
  as_of: string
  ha_connected: boolean
  lights_on: number
  lights_total: number
  lights: LightView[]
  indoor_f: number | null
  outdoor_f: number | null
  climate: ClimateView
  sleep: SleepSideView[]
  people: PersonView[]
  evening: EveningView
  system: SystemView
  active_overrides: OverrideInfo[]
}

export interface AuthMe {
  auth_mode: 'none' | 'pin'
  name: string | null
  family: string[]
  signed_in: boolean
}
