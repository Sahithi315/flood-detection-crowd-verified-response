import React, { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle2, Navigation, Radio, ShieldAlert } from 'lucide-react';

const CENTER = [16.56, 74.78];

export default function ResponderDashboard({ apiBase, liteMode }) {
  const { t } = useTranslation();
  const mapRef = useRef(null);
  const mapInstance = useRef(null);
  const layersRef = useRef({});

  const [summary, setSummary] = useState(null);
  const [reports, setReports] = useState([]);
  const [facilities, setFacilities] = useState([]);
  const [catFilter, setCatFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [verFilter, setVerFilter] = useState('');
  const [routeLine, setRouteLine] = useState(null);

  const [alertForm, setAlertForm] = useState({
    title_en: 'Flood Evacuation Advisory',
    title_kn: 'ಪ್ರವಾಹ ಸ್ಥಳಾಂತರ ಎಚ್ಚರಿಕೆ',
    message_en: 'Move to nearest safe school/community shelter immediately.',
    message_kn: 'ತಕ್ಷಣ ಹತ್ತಿರದ ಸುರಕ್ಷಿತ ಶಾಲೆ/ಸಮುದಾಯ ಆಶ್ರಯಕ್ಕೆ ತೆರಳಿ.',
    severity: 'warning',
    center_lat: 16.50,
    center_lon: 74.67,
    radius_m: 5000,
  });
  const [alertSentMsg, setAlertSentMsg] = useState('');

  const loadData = async () => {
    try {
      const [sumRes, repRes] = await Promise.all([
        fetch(`${apiBase}/api/summary`),
        fetch(`${apiBase}/api/reports`),
      ]);
      if (sumRes.ok) setSummary(await sumRes.json());
      if (repRes.ok) setReports(await repRes.json());
    } catch {
      // Offline fallback handled by SW cache
    }
  };

  useEffect(() => {
    loadData();
  }, [apiBase]);

  // Initialize Leaflet Map
  useEffect(() => {
    if (mapInstance.current) return;
    const map = L.map(mapRef.current, { center: CENTER, zoom: 11, preferCanvas: true });
    mapInstance.current = map;

    layersRef.current = {
      tiles: L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; OpenStreetMap',
        maxZoom: 18,
      }),
      flood: L.layerGroup().addTo(map),
      roads: L.layerGroup().addTo(map),
      facilities: L.layerGroup().addTo(map),
      reports: L.layerGroup().addTo(map),
      route: L.layerGroup().addTo(map),
    };
    if (!liteMode) layersRef.current.tiles.addTo(map);

    return () => {
      map.remove();
      mapInstance.current = null;
    };
  }, []);

  // Toggle Lite Mode tiles
  useEffect(() => {
    const map = mapInstance.current;
    if (!map || !layersRef.current.tiles) return;
    if (liteMode) {
      map.removeLayer(layersRef.current.tiles);
    } else if (!map.hasLayer(layersRef.current.tiles)) {
      layersRef.current.tiles.addTo(map);
    }
  }, [liteMode]);

  // Load GIS GeoJSON layers
  useEffect(() => {
    const q = liteMode ? '?lite=true' : '';
    const loadLayers = async () => {
      try {
        const [fl, rd, fac] = await Promise.all([
          fetch(`${apiBase}/api/layers/flood${q}`).then((r) => r.json()),
          fetch(`${apiBase}/api/layers/roads/blocked${q}`).then((r) => r.json()),
          fetch(`${apiBase}/api/layers/facilities${q}`).then((r) => r.json()),
        ]);

        layersRef.current.flood.clearLayers();
        L.geoJSON(fl, {
          style: (f) => {
            const c = f.properties?.confidence_mean ?? 0.5;
            const color = c >= 0.7 ? '#b91c1c' : c >= 0.5 ? '#ea580c' : '#f59e0b';
            return { color, weight: 1, fillColor: color, fillOpacity: Math.max(0.25, c * 0.55) };
          },
          onEachFeature: (f, l) => {
            const p = f.properties || {};
            l.bindPopup(`<b>Flood Zone</b><br/>Confidence: ${p.confidence_mean ?? 'N/A'}<br/>Area: ${Number(p.area_km2 || 0).toFixed(2)} km²`);
          },
        }).addTo(layersRef.current.flood);

        layersRef.current.roads.clearLayers();
        L.geoJSON(rd, {
          style: { color: '#dc2626', weight: 3, dashArray: '5, 5' },
          onEachFeature: (f, l) => {
            l.bindPopup(`<b>Blocked Road</b><br/>${f.properties?.name || 'Unnamed'} (${f.properties?.highway || ''})`);
          },
        }).addTo(layersRef.current.roads);

        layersRef.current.facilities.clearLayers();
        setFacilities(fac.features || []);
        L.geoJSON(fac, {
          pointToLayer: (f, latlng) => {
            const acc = f.properties?.accessible !== false;
            const isHosp = f.properties?.facility_type === 'hospital_clinic';
            return L.circleMarker(latlng, {
              radius: isHosp ? 7 : 5,
              color: acc ? '#15803d' : '#c2410c',
              fillColor: isHosp ? '#22c55e' : '#3b82f6',
              fillOpacity: 0.85,
              weight: 2,
            });
          },
          onEachFeature: (f, l) => {
            const p = f.properties || {};
            const label = p.is_proxy ? t('dashboard.proxyShelter') : t('dashboard.hospital');
            l.bindPopup(`<b>${p.name || 'Facility'}</b><br/>${label}<br/>Status: ${p.accessible ? 'Accessible' : 'Flood-affected'}`);
          },
        }).addTo(layersRef.current.facilities);
      } catch {
        // Ignore offline errors
      }
    };
    loadLayers();
  }, [apiBase, liteMode, t]);

  // Render report clusters
  const filteredReports = reports.filter((r) => {
    if (catFilter && r.category !== catFilter) return false;
    if (statusFilter && r.responder_status !== statusFilter) return false;
    if (verFilter && r.verification_status !== verFilter) return false;
    return true;
  });

  useEffect(() => {
    if (!layersRef.current.reports) return;
    layersRef.current.reports.clearLayers();
    filteredReports.forEach((r) => {
      const isVer = r.verification_status === 'verified';
      const color = isVer ? '#1d4ed8' : r.verification_status === 'pending' ? '#d97706' : '#64748b';
      const marker = L.circleMarker([r.lat, r.lon], {
        radius: 6 + Math.min(8, r.report_count * 2),
        color,
        weight: isVer ? 3 : 1.5,
        dashArray: isVer ? null : '3,3',
        fillColor: color,
        fillOpacity: 0.75,
      });
      marker.bindPopup(
        `<b>${t(`categories.${r.category}`)}</b> (${t(`status.${r.verification_status}`)})<br/>` +
        `Priority: <b>${r.priority_score}</b> | Reports: ${r.report_count} | People: ${r.total_people}<br/>` +
        `Flood Conf: ${r.flood_confidence} | Reliability: ${r.reliability_score}<br/>` +
        `<i>${(r.verification_reasons || []).join(' ')}</i>`
      );
      marker.addTo(layersRef.current.reports);
    });
  }, [filteredReports, t]);

  const handleStatusChange = async (id, nextStatus) => {
    await fetch(`${apiBase}/api/reports/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ responder_status: nextStatus }),
    });
    loadData();
  };

  const handleRouteToNearest = async (rep) => {
    const accFac = facilities.filter((f) => f.properties?.accessible !== false);
    if (!accFac.length) return;
    let best = accFac[0];
    let bestD = Infinity;
    for (const f of accFac) {
      const [lon, lat] = f.geometry.coordinates;
      const d = (lat - rep.lat) ** 2 + (lon - rep.lon) ** 2;
      if (d < bestD) {
        bestD = d;
        best = f;
      }
    }
    const [endLon, endLat] = best.geometry.coordinates;
    const res = await fetch(`${apiBase}/api/route?start_lat=${rep.lat}&start_lon=${rep.lon}&end_lat=${endLat}&end_lon=${endLon}`);
    if (res.ok) {
      const data = await res.json();
      setRouteLine(data);
      layersRef.current.route.clearLayers();
      const latlngs = data.coordinates.map(([lon, lat]) => [lat, lon]);
      L.polyline(latlngs, { color: '#16a34a', weight: 4 }).addTo(layersRef.current.route);
      mapInstance.current?.fitBounds(L.latLngBounds(latlngs), { padding: [40, 40] });
    }
  };

  const handlePushAlert = async (e) => {
    e.preventDefault();
    const res = await fetch(`${apiBase}/api/alerts`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(alertForm),
    });
    if (res.ok) {
      setAlertSentMsg('Alert broadcasted!');
      setTimeout(() => setAlertSentMsg(''), 3000);
    }
  };

  return (
    <div className="dashboard-grid">
      <div className="map-column">
        {summary && (
          <div className="kpi-row">
            <div className="kpi-card"><span>{t('dashboard.floodedArea')}</span><strong>{summary.flood?.total_flooded_area_km2 ?? 0} km²</strong></div>
            <div className="kpi-card"><span>{t('dashboard.exposedPop')}</span><strong>{summary.overlay?.estimated_exposed_population ?? 0}</strong></div>
            <div className="kpi-card"><span>{t('dashboard.affectedBuildings')}</span><strong>{summary.overlay?.affected_buildings ?? 0}</strong></div>
            <div className="kpi-card"><span>{t('dashboard.blockedRoads')}</span><strong>{summary.overlay?.blocked_roads ?? 0}</strong></div>
          </div>
        )}
        <div ref={mapRef} className="map-container" />
        <div className="legend-bar">
          <strong>{t('dashboard.legend')}:</strong>
          <span className="dot high" /> {t('dashboard.highConf')}
          <span className="dot med" /> {t('dashboard.medConf')}
          <span className="dot low" /> {t('dashboard.lowConf')}
          <span className="dot hosp" /> {t('dashboard.hospital')}
          <span className="dot prox" /> {t('dashboard.proxyShelter')}
        </div>
        {routeLine && (
          <div className="route-info">
            <Navigation size={16} /> Route ({routeLine.type}): <b>{routeLine.distance_km} km</b>
          </div>
        )}
        {summary?.taluk_summary?.length > 0 && (
          <div className="taluk-table-card" style={{ marginTop: '0.75rem', background: '#fff', padding: '0.75rem', borderRadius: '8px', border: '1px solid #e2e8f0', overflowX: 'auto' }}>
            <h4 style={{ margin: '0 0 0.5rem 0', fontSize: '0.9rem' }}>Per-Taluk Flood Impact Summary (Karnataka)</h4>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.8rem' }}>
              <thead>
                <tr style={{ borderBottom: '1px solid #cbd5e1', textAlign: 'left' }}>
                  <th style={{ padding: '4px 6px' }}>Taluk</th>
                  <th style={{ padding: '4px 6px', textAlign: 'right' }}>Flooded (km²)</th>
                  <th style={{ padding: '4px 6px', textAlign: 'right' }}>Buildings</th>
                  <th style={{ padding: '4px 6px', textAlign: 'right' }}>Roads (km)</th>
                  <th style={{ padding: '4px 6px', textAlign: 'right' }}>Exposed Pop</th>
                  <th style={{ padding: '4px 6px', textAlign: 'right' }}>Hosp / Shel</th>
                </tr>
              </thead>
              <tbody>
                {summary.taluk_summary.map((row) => (
                  <tr key={row.taluk} style={{ borderBottom: '1px solid #f1f5f9' }}>
                    <td style={{ padding: '4px 6px', fontWeight: 600 }}>{row.taluk}</td>
                    <td style={{ padding: '4px 6px', textAlign: 'right' }}>{row.flooded_area_km2}</td>
                    <td style={{ padding: '4px 6px', textAlign: 'right' }}>{row.affected_buildings}</td>
                    <td style={{ padding: '4px 6px', textAlign: 'right' }}>{row.flooded_road_km}</td>
                    <td style={{ padding: '4px 6px', textAlign: 'right' }}>{row.exposed_population}</td>
                    <td style={{ padding: '4px 6px', textAlign: 'right' }}>{row.hospitals_in_flood_zone} / {row.shelters_in_flood_zone}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="side-column">
        <h3><ShieldAlert size={18} /> {t('dashboard.priorityTitle')} ({filteredReports.length})</h3>
        <div className="filter-row">
          <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
            <option value="">{t('dashboard.allCategories')}</option>
            {['rescue', 'medical', 'food_water', 'shelter', 'road_block'].map((c) => (
              <option key={c} value={c}>{t(`categories.${c}`)}</option>
            ))}
          </select>
          <select value={verFilter} onChange={(e) => setVerFilter(e.target.value)}>
            <option value="">All Verification</option>
            {['verified', 'pending', 'unverified'].map((v) => (
              <option key={v} value={v}>{t(`status.${v}`)}</option>
            ))}
          </select>
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">{t('dashboard.allStatuses')}</option>
            {['open', 'assigned', 'resolved'].map((s) => (
              <option key={s} value={s}>{t(`status.${s}`)}</option>
            ))}
          </select>
        </div>

        <div className="priority-list">
          {filteredReports.slice(0, 25).map((r) => (
            <div key={r.id} className={`priority-card ${r.verification_status}`}>
              <div className="card-top">
                <span className="badge cat">{t(`categories.${r.category}`)}</span>
                <span className={`badge ver-${r.verification_status}`}>{t(`status.${r.verification_status}`)}</span>
                <span className="score">P: {r.priority_score.toFixed(2)}</span>
              </div>
              <div className="card-meta">
                👥 {r.total_people} | 🗂️ {r.report_count} reports | 🌊 Conf: {r.flood_confidence} | 🏥 {r.nearest_facility_km} km
              </div>
              {r.sample_texts?.[0] && <p className="sample-text">"{r.sample_texts[0]}"</p>}
              <div className="card-actions">
                <button onClick={() => handleStatusChange(r.id, 'assigned')}>{t('dashboard.assign')}</button>
                <button onClick={() => handleStatusChange(r.id, 'resolved')}><CheckCircle2 size={14} /> {t('dashboard.resolve')}</button>
                <button onClick={() => handleRouteToNearest(r)}><Navigation size={14} /> {t('dashboard.routeToSafe')}</button>
              </div>
            </div>
          ))}
        </div>

        <form className="alert-box" onSubmit={handlePushAlert}>
          <h4><Radio size={16} /> {t('dashboard.pushAlert')}</h4>
          <input value={alertForm.title_en} onChange={(e) => setAlertForm({ ...alertForm, title_en: e.target.value })} placeholder="Title (EN)" />
          <input value={alertForm.title_kn} onChange={(e) => setAlertForm({ ...alertForm, title_kn: e.target.value })} placeholder="Title (KN)" />
          <button type="submit"><AlertTriangle size={14} /> {t('dashboard.pushAlert')}</button>
          {alertSentMsg && <span className="ok-msg">{alertSentMsg}</span>}
        </form>
      </div>
    </div>
  );
}
