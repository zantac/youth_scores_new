// An anonymous, per-install id. Generated once and kept in localStorage; it is
// not an FCM token and carries no personal data. Used for the admin's follower
// tally and to drop a device's repeat ad events (the native app has its own).
const LS_DEVICE_ID = 'deviceId';

export function deviceId(): string | undefined {
  try {
    let id = localStorage.getItem(LS_DEVICE_ID);
    if (!id) {
      id = (crypto.randomUUID?.() ?? `w-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`);
      localStorage.setItem(LS_DEVICE_ID, id);
    }
    return id;
  } catch {
    return undefined; // storage blocked — events are still sent, just without an id
  }
}
