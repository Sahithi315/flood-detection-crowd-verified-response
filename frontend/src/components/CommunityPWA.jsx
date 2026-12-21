import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Ambulance, Droplets, Home, LifeBuoy, MapPin, OctagonAlert, Send, WifiOff } from 'lucide-react';
import { getAllLocalReports, saveLocalReport, syncOfflineQueue } from '../offlineQueue';

const CATEGORY_ICONS = [
  { id: 'rescue', icon: LifeBuoy, color: '#dc2626' },
  { id: 'medical', icon: Ambulance, color: '#ea580c' },
  { id: 'food_water', icon: Droplets, color: '#0284c7' },
  { id: 'shelter', icon: Home, color: '#16a34a' },
  { id: 'road_block', icon: OctagonAlert, color: '#7c3aed' },
];

export default function CommunityPWA({ apiBase, isOnline }) {
  const { t, i18n } = useTranslation();
  const [selectedCat, setSelectedCat] = useState('rescue');
  const [lat, setLat] = useState(16.50);
  const [lon, setLon] = useState(74.67);
  const [gpsStatus, setGpsStatus] = useState('');
  const [peopleCount, setPeopleCount] = useState(2);
  const [text, setText] = useState('');
  const [myReports, setMyReports] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [nearestFac, setNearestFac] = useState(null);
  const [submitState, setSubmitState] = useState('');

  const refreshLocalAndAlerts = async () => {
    const local = await getAllLocalReports();
    setMyReports(local.sort((a, b) => b.offline_created_at.localeCompare(a.offline_created_at)));

    if (navigator.onLine) {
      try {
        const [aRes, fRes] = await Promise.all([
          fetch(`${apiBase}/api/alerts?lat=${lat}&lon=${lon}`),
          fetch(`${apiBase}/api/layers/facilities?lite=true`),
        ]);
        if (aRes.ok) {
          const al = await aRes.json();
          setAlerts(al);
        }
        if (fRes.ok) {
          const fac = await fRes.json();
          const acc = (fac.features || []).filter((f) => f.properties?.accessible !== false);
          if (acc.length) {
            let best = acc[0];
            let bestD = Infinity;
            for (const f of acc) {
              const [flon, flat] = f.geometry.coordinates;
              const d = (flat - lat) ** 2 + (flon - lon) ** 2;
              if (d < bestD) { bestD = d; best = f; }
            }
            setNearestFac(best.properties);
          }
        }
      } catch {
        // Offline safe
      }
    }
  };

  useEffect(() => {
    refreshLocalAndAlerts();
  }, [lat, lon, isOnline, apiBase]);

  const handleGetGps = () => {
    if (!navigator.geolocation) {
      setGpsStatus(t('community.gpsFallback'));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLat(Number(pos.coords.latitude.toFixed(5)));
        setLon(Number(pos.coords.longitude.toFixed(5)));
        setGpsStatus(t('community.gpsActive'));
      },
      () => setGpsStatus(t('community.gpsFallback')),
      { enableHighAccuracy: true, timeout: 6000 }
    );
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    const clientId = crypto.randomUUID ? crypto.randomUUID() : `cid-${Date.now()}-${Math.random()}`;
    const record = {
      client_id: clientId,
      type: selectedCat,
      lat: Number(lat),
      lon: Number(lon),
      text,
      people_count: Number(peopleCount),
      offline_created_at: new Date().toISOString(),
      sync_status: 'saved_offline',
    };

    await saveLocalReport(record);
    if (navigator.onLine) {
      const synced = await syncOfflineQueue(apiBase);
      setSubmitState(synced > 0 ? t('community.sent') : t('community.savedOffline'));
    } else {
      setSubmitState(t('community.savedOffline'));
    }
    setText('');
    refreshLocalAndAlerts();
  };

  return (
    <div className="pwa-container">
      {alerts.length > 0 && (
        <div className="pwa-alert-banner">
          <strong>{t('community.alertsTitle')}:</strong>
          {alerts.map((a) => (
            <div key={a.id} className="pwa-alert-item">
              <b>{i18n.language === 'kn' ? a.title_kn : a.title_en}</b> — {i18n.language === 'kn' ? a.message_kn : a.message_en}
            </div>
          ))}
        </div>
      )}

      {nearestFac && (
        <div className="pwa-safe-card">
          <strong>{t('community.nearestSafe')}:</strong> {nearestFac.name || 'Shelter'} ({nearestFac.is_proxy ? t('dashboard.proxyShelter') : t('dashboard.hospital')})
        </div>
      )}

      <form className="pwa-form" onSubmit={handleSubmit}>
        <h3>{t('community.step1')}</h3>
        <div className="tap-grid">
          {CATEGORY_ICONS.map(({ id, icon: Icon, color }) => (
            <button
              type="button"
              key={id}
              className={`tap-btn ${selectedCat === id ? 'active' : ''}`}
              style={{ borderColor: selectedCat === id ? color : '#cbd5e1' }}
              onClick={() => setSelectedCat(id)}
            >
              <Icon size={28} color={color} />
              <span>{t(`categories.${id}`)}</span>
            </button>
          ))}
        </div>

        <h3>{t('community.step2')}</h3>
        <div className="gps-row">
          <button type="button" className="gps-btn" onClick={handleGetGps}>
            <MapPin size={18} /> {t('community.useGps')}
          </button>
          <span>{gpsStatus || `${lat}, ${lon}`}</span>
        </div>
        <div className="coord-inputs">
          <label>Lat <input type="number" step="0.0001" value={lat} onChange={(e) => setLat(e.target.value)} /></label>
          <label>Lon <input type="number" step="0.0001" value={lon} onChange={(e) => setLon(e.target.value)} /></label>
          <label>{t('community.peopleCount')} <input type="number" min="1" max="500" value={peopleCount} onChange={(e) => setPeopleCount(e.target.value)} /></label>
        </div>
        <textarea
          rows={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={t('community.detailsPlaceholder')}
        />

        <h3>{t('community.step3')}</h3>
        <button type="submit" className="submit-big-btn">
          {isOnline ? <Send size={20} /> : <WifiOff size={20} />} {t('community.submitBtn')}
        </button>
        {submitState && <div className="submit-feedback">{submitState}</div>}
      </form>

      <div className="my-reports">
        <h4>{t('community.myReports')} ({myReports.length})</h4>
        {myReports.map((r) => (
          <div key={r.client_id} className="my-report-row">
            <span><b>{t(`categories.${r.type}`)}</b> ({r.people_count})</span>
            <span className={`sync-pill ${r.sync_status}`}>
              {r.sync_status === 'sent' ? t('community.sent') : t('community.savedOffline')}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
