/**
 * IndexedDB Offline Report Queue
 * Stores citizen reports locally when offline or network fails,
 * and auto-syncs idempotently via client_id UUID when online.
 */

const DB_NAME = 'krishna-flood-offline';
const STORE_NAME = 'reports';
const DB_VERSION = 1;

function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'client_id' });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function saveLocalReport(report) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite');
    tx.objectStore(STORE_NAME).put(report);
    tx.oncomplete = () => resolve(report);
    tx.onerror = () => reject(tx.error);
  });
}

export async function getAllLocalReports() {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly');
    const req = tx.objectStore(STORE_NAME).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror = () => reject(req.error);
  });
}

export async function syncOfflineQueue(apiBaseUrl) {
  const all = await getAllLocalReports();
  const pending = all.filter((r) => r.sync_status === 'saved_offline');
  let syncedCount = 0;

  for (const item of pending) {
    try {
      const res = await fetch(`${apiBaseUrl}/api/reports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          client_id: item.client_id,
          type: item.type,
          lat: item.lat,
          lon: item.lon,
          text: item.text,
          people_count: item.people_count,
          offline_created_at: item.offline_created_at,
          is_synthetic: false,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        await saveLocalReport({
          ...item,
          sync_status: 'sent',
          server_response: data,
        });
        syncedCount += 1;
      }
    } catch {
      // Remain in saved_offline state until next connectivity window
    }
  }
  return syncedCount;
}
