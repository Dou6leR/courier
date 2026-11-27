import { api } from "@/lib/api";
import type {
  AdminOrder,
  AdminOrderDetail,
  AdminOrdersFilter,
  AdminOrderStats,
} from "../types";

export const adminOrdersApi = {
  list: (filters: AdminOrdersFilter = {}) =>
    api
      .get<AdminOrder[]>("/admins/orders", {
        params: {
          status: filters.status ?? "all",
          search: filters.search || undefined,
          limit: filters.limit,
          offset: filters.offset,
        },
      })
      .then((r) => r.data),

  stats: () =>
    api.get<AdminOrderStats>("/admins/orders/stats").then((r) => r.data),

  get: (id: number) =>
    api.get<AdminOrderDetail>(`/admins/orders/${id}`).then((r) => r.data),

  cancel: (id: number) =>
    api.post<AdminOrderDetail>(`/admins/orders/${id}/cancel`).then((r) => r.data),

  refund: (id: number) =>
    api.post<AdminOrderDetail>(`/admins/orders/${id}/refund`).then((r) => r.data),
};
