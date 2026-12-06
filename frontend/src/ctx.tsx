import { createContext, useCallback, useContext, useEffect, useMemo, useState, ReactNode } from 'react'
import { api, useFetch } from './lib'

export interface Filters { date_from: string; date_to: string; plant_ids: number[]; product_id: number | null; category_id: number | null }
const EMPTY: Filters = { date_from: '', date_to: '', plant_ids: [], product_id: null, category_id: null }

interface Ctx {
  datasets: any[]; dataset: any | null; datasetId: number | null; setDatasetId: (id: number) => void; refreshDatasets: () => void
  filters: Filters; setFilters: (f: Filters) => void
  plants: any[]; products: any[]; categories: any[]
  query: (extra?: Record<string, any>) => string
  loading: boolean; error: string | null
}
const C = createContext<Ctx>(null as any)
export const useApp = () => useContext(C)

export function AppProvider({ children }: { children: ReactNode }) {
  const ds = useFetch<any[]>('/api/datasets')
  const plants = useFetch<any[]>('/api/master/plants')
  const products = useFetch<any[]>('/api/master/products')
  const cats = useFetch<any[]>('/api/master/categories')
  const [datasetId, setId] = useState<number | null>(() => Number(localStorage.getItem('gmi_dataset')) || null)
  const [filters, setFilters] = useState<Filters>(EMPTY)

  useEffect(() => {
    if (ds.data?.length && !ds.data.some(d => d.id === datasetId)) setId(ds.data[0].id)
  }, [ds.data, datasetId])
  const setDatasetId = useCallback((id: number) => { localStorage.setItem('gmi_dataset', String(id)); setId(id); setFilters(EMPTY) }, [])
  const dataset = ds.data?.find(d => d.id === datasetId) ?? null

  const query = useCallback((extra: Record<string, any> = {}) => {
    const p = new URLSearchParams()
    if (datasetId) p.set('dataset_id', String(datasetId))
    if (filters.date_from) p.set('date_from', filters.date_from)
    if (filters.date_to) p.set('date_to', filters.date_to)
    if (filters.plant_ids.length) p.set('plant_ids', filters.plant_ids.join(','))
    if (filters.product_id) p.set('product_id', String(filters.product_id))
    if (filters.category_id) p.set('category_id', String(filters.category_id))
    Object.entries(extra).forEach(([k, v]) => v != null && v !== '' && p.set(k, String(v)))
    return p.toString()
  }, [datasetId, filters])

  const value = useMemo<Ctx>(() => ({
    datasets: ds.data || [], dataset, datasetId, setDatasetId, refreshDatasets: () => { ds.reload(); plants.reload(); products.reload() },
    filters, setFilters, plants: plants.data || [], products: products.data || [], categories: cats.data || [], query,
    loading: ds.loading, error: ds.error,
  }), [ds.data, ds.loading, ds.error, dataset, datasetId, filters, plants.data, products.data, cats.data, query])
  return <C.Provider value={value}>{children}</C.Provider>
}

export { api }
