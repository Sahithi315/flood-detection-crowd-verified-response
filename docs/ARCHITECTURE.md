# System Architecture

```mermaid
flowchart TD
    subgraph GIS["1. Geospatial & SAR Pipeline (/gis)"]
        GEE["Google Earth Engine<br/>Sentinel-1 GRD + JRC GSW + SRTM + MERIT HAND + WorldPop + Open Buildings"] --> FD["flood_detection.py<br/>Speckle Filter, Otsu Threshold, Confidence (0-1)"]
        OSM["OpenStreetMap (Overpass/OSMnx)<br/>Roads, Hospitals, Proxy Shelters, Buildings"] --> OE["overlay_exposure.py<br/>Merge Buildings, Blocked Roads, 500m Exposure Grid"]
        FD --> OE
        OE --> GEO["Processed GeoJSONs & _lite.geojson"]
        KSNDMC["User KSNDMC CSV/GeoJSON"] --> VAL["validate.py<br/>IoU, Precision/Recall, Spearman Rho"]
        OE --> VAL
    end

    subgraph BE["2. Backend & Crowd-Intelligence (/backend)"]
        GEO --> API["FastAPI + GZipMiddleware<br/>/api/layers/* (?bbox, ?lite=true)"]
        API --> ING["Idempotent Ingestion (client_id UUID)"]
        ING --> CLS["classifier.py<br/>Kannada + English Rules & TF-IDF Fallback"]
        CLS --> DEDUP["intelligence.py<br/>Spatial (100m) + Temporal + Text Clustering"]
        DEDUP --> VER["Multi-Factor Verification<br/>SAR Confidence + Corroboration + Completeness"]
        VER --> PRIO["Priority Scorer<br/>Configurable Weighted Urgency"]
        PRIO --> DB[("SQLite + SQLAlchemy")]
        API --> RTE["routing.py<br/>Accessible Road Graph (Excludes Blocked Roads)"]
    end

    subgraph FE["3. Frontend & Offline PWA (/frontend)"]
        API --> DASH["Responder Dashboard<br/>Confidence Shading, Priority Panel, Alerts"]
        API <-->|"Auto-Sync when Online"| IDB["IndexedDB Offline Queue"]
        IDB <--> PWA["Community PWA (Kannada + English)<br/>3-Tap Reporting, Lite Mode, Service Worker"]
    end
```
