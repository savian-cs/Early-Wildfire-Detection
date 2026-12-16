import streamlit as st
import pydeck as pdk
import requests
from datetime import datetime, timedelta, timezone

REQUEST_TIMEOUT = 10  # seconds; keeps one slow API call from freezing the app

st.set_page_config(page_title="Fire Risk Intelligence Platform", layout="wide")
st.title("Fire Risk Intelligence Platform (Prototype)")

# -------------------------------------------------
# 1. DATES (timezone-aware; datetime.utcnow() is deprecated)
# -------------------------------------------------
today = datetime.now(timezone.utc).date()
yesterday = today - timedelta(days=1)

# -------------------------------------------------
# 2. FWI FETCH (cached per zone)
# -------------------------------------------------

@st.cache_data(ttl=3600)
def get_fwi_series(lat, lon, start_date, end_date):
    """Return (today_fwi, yesterday_fwi) for a location. Falls back to (0.0, 0.0)."""
    try:
        r = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "fire_weather_index": "true",
                "timezone": "UTC",
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
            timeout=REQUEST_TIMEOUT,
        )
        r.raise_for_status()
        fwi_list = r.json().get("fire_weather_index", {}).get("fwi", [])
        # The API can return null values; drop them so comparisons don't fail later
        fwi_list = [v for v in fwi_list if v is not None]

        if not fwi_list:
            return 0.0, 0.0
        if len(fwi_list) == 1:
            return fwi_list[0], fwi_list[0]

        return fwi_list[-1], fwi_list[0]  # (today, yesterday)
    except (requests.RequestException, ValueError):
        return 0.0, 0.0

# -------------------------------------------------
# 3. GEOCODER (cached)
# -------------------------------------------------

@st.cache_data
def geocode_place(name):
    """Return (lat, lon) for a place name, or (None, None) if not found."""
    try:
        # requests URL-encodes the params, so names with spaces or symbols are safe
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": name, "format": "json", "limit": 1},
            headers={"User-Agent": "FireRiskApp"},  # Nominatim requires a User-Agent
            timeout=REQUEST_TIMEOUT,
        )
        r.raise_for_status()
        results = r.json()
        if not results:
            return None, None
        return float(results[0]["lat"]), float(results[0]["lon"])
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return None, None

# -------------------------------------------------
# 4. INITIAL ZONES
# -------------------------------------------------

if "zones" not in st.session_state:
    st.session_state.zones = [
        {"name": "Davidson Zone A", "lat": 35.500, "lon": -80.840, "radius_m": 8000},
        {"name": "Davidson Zone B", "lat": 35.600, "lon": -80.900, "radius_m": 8000},
        {"name": "Pakistan Zone A", "lat": 33.700, "lon": 73.100, "radius_m": 8000},
    ]

# -------------------------------------------------
# 5. SIDEBAR FORMS
# -------------------------------------------------

st.sidebar.header("Add / Manage Zones")

# --- Add by name ---
with st.sidebar.form("add_by_name"):
    zone_name_input = st.text_input("Place name (e.g., 'Davidson College')")
    radius_km = st.slider("Radius (km)", 5, 30, 10)
    submitted = st.form_submit_button("Add Zone by Name")

    if submitted and zone_name_input.strip():
        lat, lon = geocode_place(zone_name_input.strip())
        if lat is not None:
            st.session_state.zones.append({
                "name": zone_name_input.strip(),
                "lat": lat,
                "lon": lon,
                "radius_m": int(radius_km * 1000),
            })
            st.sidebar.success(f"Added zone: {zone_name_input.strip()}")
        else:
            st.sidebar.error("Place not found.")

# --- Add by coordinates ---
with st.sidebar.form("add_by_coord"):
    coord_zone_name = st.text_input("Zone name", "Custom Zone")
    lat_input = st.number_input("Latitude", -90.0, 90.0, 35.500)
    lon_input = st.number_input("Longitude", -180.0, 180.0, -80.840)
    radius_km2 = st.slider("Radius (km)", 5, 30, 10)
    submitted2 = st.form_submit_button("Add Zone by Coordinates")

    if submitted2:
        st.session_state.zones.append({
            "name": coord_zone_name.strip(),
            "lat": float(lat_input),
            "lon": float(lon_input),
            "radius_m": int(radius_km2 * 1000),
        })
        st.sidebar.success(f"Added zone: {coord_zone_name.strip()}")

# --- Manage existing zones ---
st.sidebar.subheader("Manage Existing Zones")
for i, z in enumerate(st.session_state.zones):
    with st.sidebar.expander(z["name"]):
        new_radius = st.number_input(
            "Radius (km)", 1.0, 100.0, float(z["radius_m"] / 1000),
            key=f"radius_{i}"
        )
        st.session_state.zones[i]["radius_m"] = int(new_radius * 1000)

        if st.button(f"Remove {z['name']}", key=f"remove_{i}"):
            st.session_state.zones.pop(i)
            st.rerun()  # st.experimental_rerun() is deprecated

# -------------------------------------------------
# 6. COMPUTE FWI
# -------------------------------------------------

def compute_zone_fwi(zones):
    results = []
    for z in zones:
        today_fwi, yesterday_fwi = get_fwi_series(
            z["lat"], z["lon"], yesterday, today
        )  # cached per zone
        results.append({
            "name": z["name"],
            "lat": z["lat"],
            "lon": z["lon"],
            "radius_m": z["radius_m"],
            "fwi_today": today_fwi,
            "fwi_yesterday": yesterday_fwi,
        })
    return results

data = compute_zone_fwi(st.session_state.zones)

# -------------------------------------------------
# 7. RISK + TREND HELPERS
# -------------------------------------------------

def risk_to_color(fwi):
    if fwi < 5: return [0, 180, 0]
    if fwi < 15: return [255, 255, 0]
    if fwi < 30: return [255, 165, 0]
    if fwi < 45: return [255, 80, 0]
    return [200, 0, 0]

def risk_level(fwi):
    if fwi < 5: return "Low"
    if fwi < 15: return "Moderate"
    if fwi < 30: return "High"
    if fwi < 45: return "Very High"
    return "Extreme"

def trend_icon(today_val, yesterday_val):
    diff = today_val - yesterday_val
    if diff > 0.5: return "📈 Rising"
    if diff < -0.5: return "📉 Falling"
    return "➡️ Stable"

# -------------------------------------------------
# 8. BUILD PLOT DATA
# -------------------------------------------------

plot_data = []
for row in data:
    fwi = row["fwi_today"]
    plot_data.append({
        "name": row["name"],
        "lat": row["lat"],
        "lon": row["lon"],
        "radius_m": row["radius_m"],
        "color": risk_to_color(fwi),
        "tooltip_name": row["name"],
        "tooltip_fwi": f"FWI: {fwi:.1f} ({risk_level(fwi)})",
        "tooltip_trend": trend_icon(row["fwi_today"], row["fwi_yesterday"]),
        "tooltip_radius": f"Radius: {row['radius_m'] / 1000:.1f} km",
    })

# -------------------------------------------------
# 9. MAP
# -------------------------------------------------

layer = pdk.Layer(
    "ScatterplotLayer",
    plot_data,
    get_position=["lon", "lat"],
    get_fill_color="color",
    get_radius="radius_m",
    pickable=True,
    auto_highlight=True,
)

view_state = pdk.ViewState(latitude=35.5, longitude=-80.8, zoom=3)

tooltip = {
    "html": (
        "<b>{tooltip_name}</b><br/>"
        "{tooltip_fwi}<br/>"
        "{tooltip_trend}<br/>"
        "{tooltip_radius}"
    ),
    "style": {
        "color": "white",
        "background-color": "rgba(0, 0, 0, 0.85)",
        "padding": "6px 10px",
        "border-radius": "6px",
        "font-size": "14px",
        "pointer-events": "none",
    },
}

st.pydeck_chart(pdk.Deck(layers=[layer], initial_view_state=view_state, tooltip=tooltip))

# -------------------------------------------------
# 10. LEGEND + TABLE
# -------------------------------------------------

st.markdown("### Fire Risk Legend (FWI)")
st.markdown("""
- 🟩 **Low** (FWI < 5)
- 🟨 **Moderate** (5–15)
- 🟧 **High** (15–30)
- 🟥 **Very High** (30–45)
- ⬛ **Extreme** (>45)
""")

st.markdown("### Zone Data (Fire Weather Index)")
st.dataframe(data)
