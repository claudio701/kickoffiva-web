import { eq } from "drizzle-orm";
import { notifPrefs } from "@db/schema";
import { getDb } from "./connection";
import type { CanalNotif } from "../notify";

export async function getNotifPref(userId: number) {
  const row = await getDb().query.notifPrefs.findFirst({
    where: eq(notifPrefs.userId, userId),
  });
  return row ?? null;
}

export async function saveNotifPref(
  userId: number,
  canal: CanalNotif,
  whatsapp: string | null,
  email: string | null,
  activa: boolean,
) {
  const db = getDb();
  await db
    .insert(notifPrefs)
    .values({ userId, canal, whatsapp, email, activa })
    .onDuplicateKeyUpdate({ set: { canal, whatsapp, email, activa } });
  return getNotifPref(userId);
}
