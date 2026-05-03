import { computed, ref, watch } from 'vue'

export function usePagination(items, { initialPageSize = 20, pageSizeOptions = [20, 50, 100] } = {}) {
  const currentPage = ref(1)
  const pageSize = ref(initialPageSize)

  const total = computed(() => items.value.length)
  const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
  const pagedItems = computed(() => {
    const start = (currentPage.value - 1) * pageSize.value
    return items.value.slice(start, start + pageSize.value)
  })

  const resetPage = () => {
    currentPage.value = 1
  }

  watch(total, () => {
    if (currentPage.value > pageCount.value) {
      currentPage.value = pageCount.value
    }
  })

  watch(pageSize, resetPage)

  return {
    currentPage,
    pageSize,
    pageSizeOptions,
    total,
    pagedItems,
    resetPage
  }
}
