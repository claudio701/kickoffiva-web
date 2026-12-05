import { z } from "zod";
import { createRouter, authedQuery } from "./middleware";
import { getPanel, toggleTarea } from "./queries/iva";

export const ivaRouter = createRouter({
  /** Panel completo del cliente: cierres IVA, checklist del mes y anotaciones. */
  panel: authedQuery.query(({ ctx }) => getPanel(ctx.user.id)),

  /** Marca/desmarca una tarea del orden tributario del mes. */
  toggleTarea: authedQuery
    .input(z.object({ tareaId: z.number().int().positive(), done: z.boolean() }))
    .mutation(({ ctx, input }) => toggleTarea(ctx.user.id, input.tareaId, input.done)),
});
