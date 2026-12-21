import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Globe, Wifi, WifiOff, Zap } from 'lucide-react';
import ResponderDashboard from './components/ResponderDashboard';
import CommunityPWA from './components/CommunityPWA';
import { syncOfflineQueue } from './offlineQueue';

const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';

export default function App() {
  const { t, i18n } = useTranslation();
  const [tab, setTab] = useState('responder');
  const [liteMode, setLiteMode] = useState(false);
  const [isOnline, setIsOnline] = useState(navigator.onLine);
  const [syncBanner, setSyncBanner] = useState('');

  useEffect(() => {
    const onOnline = async () => {
      setIsOnline(true);
      setSyncBanner(t('syncPending'));
      const count = await syncOfflineQueue(API_BASE);
      setSyncBanner(count > 0 ? `Synced ${count} offline report(s)!` : '');
      setTimeout(() => setSyncBanner(''), 3500);
    };
    const onOffline = () => setIsOnline(false);

    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, [t]);

  const toggleLang = () => {
    i18n.changeLanguage(i18n.language === 'en' ? 'kn' : 'en');
  };

  return (
    <div className="app-shell">
      <div className="synthetic-banner">⚠️ {t('syntheticBanner')}</div>

      <header className="top-bar">
        <div className="brand">
          <strong>{t('appTitle')}</strong>
          <span className={`net-pill ${isOnline ? 'on' : 'off'}`}>
            {isOnline ? <Wifi size={14} /> : <WifiOff size={14} />} {isOnline ? t('online') : t('offline')}
          </span>
        </div>

        <div className="nav-actions">
          <button className={tab === 'responder' ? 'tab-btn active' : 'tab-btn'} onClick={() => setTab('responder')}>
            {t('responderTab')}
          </button>
          <button className={tab === 'community' ? 'tab-btn active' : 'tab-btn'} onClick={() => setTab('community')}>
            {t('communityTab')}
          </button>
          <button className={`util-btn ${liteMode ? 'lite-on' : ''}`} onClick={() => setLiteMode(!liteMode)}>
            <Zap size={14} /> {t('liteMode')}
          </button>
          <button className="util-btn" onClick={toggleLang}>
            <Globe size={14} /> {i18n.language === 'en' ? 'ಕನ್ನಡ' : 'English'}
          </button>
        </div>
      </header>

      {syncBanner && <div className="sync-banner">{syncBanner}</div>}

      <main className="main-area">
        {tab === 'responder' ? (
          <ResponderDashboard apiBase={API_BASE} liteMode={liteMode} />
        ) : (
          <CommunityPWA apiBase={API_BASE} isOnline={isOnline} />
        )}
      </main>
    </div>
  );
}
