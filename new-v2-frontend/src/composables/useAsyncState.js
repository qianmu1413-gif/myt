import { ref } from 'vue'
import { readDetail } from '../lib/http'

export const useAsyncState = (initialValue) => {
  const data = ref(initialValue)
  const loading = ref(false)
  const error = ref('')

  const run = async (factory, options = {}) => {
    const { silent = false } = options
    if (!silent) {
      loading.value = true
    }
    error.value = ''
    try {
      const result = await factory()
      data.value = result
      return result
    } catch (err) {
      error.value = readDetail(err)
      throw err
    } finally {
      loading.value = false
    }
  }

  return {
    data,
    loading,
    error,
    run
  }
}
