import { http } from '../lib/http'

export const fetchOverview = async () => {
  const [stats, tasks, devices, accounts] = await Promise.all([
    http.get('/api/v1/statistics/overview'),
    http.get('/api/v1/tasks/', { params: { limit: 8 } }),
    http.get('/api/v1/devices/', { params: { limit: 8, managed_only: true } }),
    http.get('/api/v1/accounts/overview', { params: { limit: 8 } })
  ])

  return {
    statistics: stats.data?.data || {},
    tasks: tasks.data?.data || {},
    devices: devices.data || {},
    accounts: accounts.data || {}
  }
}
