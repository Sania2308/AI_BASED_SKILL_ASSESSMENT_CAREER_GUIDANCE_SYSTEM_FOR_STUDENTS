/**
 * SkillGuide GIS Leaflet Interactive Mapping
 * Authentic verified academic campus geocoding, multi-criteria filtering,
 * privacy-preserving geolocation snapping, and peer skill-exchange popups.
 */

let leafletMap = null;
let markerLayerGroup = null;

function getCsrfToken() {
    const metaTag = document.querySelector('meta[name="csrf-token"]');
    if (metaTag) return metaTag.getAttribute('content');
    const inputTag = document.querySelector('input[name="csrf_token"]');
    if (inputTag) return inputTag.value;
    return '';
}

function initGisSkillMap() {
    const mapCanvas = document.getElementById('gisMapCanvas');
    if (!mapCanvas) return;

    // Initialize Map with default view centered on Bengaluru Tech Hub
    leafletMap = L.map('gisMapCanvas', {
        center: [12.9716, 77.5946],
        zoom: 12,
        zoomControl: true,
        scrollWheelZoom: true
    });

    // Add OpenStreetMap Tile Layer
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> contributors | SkillGuide Academic GIS'
    }).addTo(leafletMap);

    markerLayerGroup = L.layerGroup().addTo(leafletMap);

    // Initial marker fetch
    loadPeerMarkers();

    // Setup filter event listeners
    const skillSelect = document.getElementById('mapSkillFilter');
    const levelSelect = document.getElementById('mapLevelFilter');
    const citySelect = document.getElementById('mapCityFilter');
    const availSelect = document.getElementById('mapAvailFilter');

    if (skillSelect) skillSelect.addEventListener('change', loadPeerMarkers);
    if (levelSelect) levelSelect.addEventListener('change', loadPeerMarkers);
    if (citySelect) citySelect.addEventListener('change', loadPeerMarkers);
    if (availSelect) availSelect.addEventListener('change', loadPeerMarkers);

    setTimeout(() => {
        leafletMap.invalidateSize();
    }, 300);
}

async function loadPeerMarkers() {
    if (!markerLayerGroup || !leafletMap) return;

    const skill = document.getElementById('mapSkillFilter') ? document.getElementById('mapSkillFilter').value : 'all';
    const level = document.getElementById('mapLevelFilter') ? document.getElementById('mapLevelFilter').value : 'all';
    const city = document.getElementById('mapCityFilter') ? document.getElementById('mapCityFilter').value : 'all';
    const avail = document.getElementById('mapAvailFilter') ? document.getElementById('mapAvailFilter').value : 'all';

    const countBadge = document.getElementById('mapPeerCountBadge');
    if (countBadge) {
        countBadge.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Updating...';
    }

    try {
        const queryParams = new URLSearchParams({
            skill: skill,
            level: level,
            city: city,
            availability: avail
        });

        const res = await fetch(`/api/gis-markers?${queryParams.toString()}`);
        if (!res.ok) throw new Error(`HTTP error ${res.status}`);
        const data = await res.json();

        markerLayerGroup.clearLayers();

        // Update badge
        if (countBadge) {
            countBadge.innerHTML = `<i class="bi bi-people-fill me-1"></i> ${data.count} Peer${data.count === 1 ? '' : 's'} Located`;
        }

        // Empty state alert toggle
        const emptyStateEl = document.getElementById('gisEmptyState');
        if (emptyStateEl) {
            if (!data.markers || data.markers.length === 0) {
                emptyStateEl.classList.remove('d-none');
            } else {
                emptyStateEl.classList.add('d-none');
            }
        }

        // Update user location bar if provided
        if (data.user_location && data.user_location.has_location) {
            const locDisplay = document.getElementById('myLocationDisplay');
            if (locDisplay) {
                const inst = data.user_location.institution;
                const c = data.user_location.city;
                const s = data.user_location.state;
                let text = inst ? `${inst}${c ? ' • ' + c : ''}` : `${c}${s ? ', ' + s : ''}`;
                locDisplay.textContent = text;
            }
        }

        if (data.markers && data.markers.length > 0) {
            const bounds = [];

            data.markers.forEach(p => {
                // Ensure valid latitude and longitude
                if (typeof p.lat !== 'number' || typeof p.lng !== 'number') return;
                if (p.lat < -90 || p.lat > 90 || p.lng < -180 || p.lng > 180) return;

                bounds.push([p.lat, p.lng]);

                // Marker dot color based on match and availability
                const pinGradient = p.match >= 70 ?
                    'linear-gradient(135deg, #10b981, #059669)' :
                    'linear-gradient(135deg, #4f46e5, #7c3aed)';

                const statusIndicator = p.is_available ?
                    `<span title="Available for Skill Swap" style="position: absolute; top: -2px; right: -2px; width: 12px; height: 12px; background: #10b981; border: 2px solid #fff; border-radius: 50%;"></span>` :
                    '';

                const markerIcon = L.divIcon({
                    className: 'custom-gis-pin-wrapper',
                    html: `
                        <div style="position: relative; display: inline-block;">
                            <div style="
                                background: ${pinGradient};
                                color: #fff;
                                width: 38px;
                                height: 38px;
                                border-radius: 50%;
                                display: flex;
                                align-items: center;
                                justify-content: center;
                                font-weight: 700;
                                box-shadow: 0 4px 14px rgba(79, 70, 229, 0.45);
                                border: 2.5px solid #fff;
                                font-size: 14px;
                                cursor: pointer;
                                transition: transform 0.2s ease;
                            " onmouseover="this.style.transform='scale(1.1)'" onmouseout="this.style.transform='scale(1.0)'">
                                ${p.name.charAt(0).toUpperCase()}
                            </div>
                            ${statusIndicator}
                        </div>
                    `,
                    iconSize: [38, 38],
                    iconAnchor: [19, 19],
                    popupAnchor: [0, -20]
                });

                const verifiedHtml = (p.verified_skills && p.verified_skills.length) ?
                    p.verified_skills.map(v => `<span class="badge bg-primary-subtle text-primary border border-primary-subtle me-1 mb-1">${v.skill} (${v.level} ${v.score}%)</span>`).join('') :
                    '<span class="text-muted small fst-italic">No verified skills yet</span>';

                const learningHtml = (p.learning_skills && p.learning_skills.length) ?
                    p.learning_skills.map(s => `<span class="badge bg-light text-dark border me-1 mb-1">${s}</span>`).join('') :
                    '<span class="text-muted small fst-italic">None declared</span>';

                const teachSkillNames = (p.verified_skills || []).map(v => v.skill);

                const institutionLabel = p.institution || (p.city ? `${p.city}, ${p.state}` : p.location_label);

                const popupContent = `
                    <div style="font-family: 'Plus Jakarta Sans', system-ui, sans-serif; min-width: 250px; max-width: 290px; padding: 4px;">
                        <div style="display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px;">
                            <strong style="font-size: 15px; color: #0f172a;">${p.name}</strong>
                            <span class="badge ${p.match >= 70 ? 'bg-success' : 'bg-primary'}" style="font-size: 11px; font-weight: 600;">
                                ${p.match}% Match
                            </span>
                        </div>
                        <div style="font-size: 11px; color: #475569; margin-bottom: 4px;">
                            <i class="bi bi-mortarboard me-1 text-primary"></i> ${p.course} &bull; ${p.year}
                        </div>
                        <div style="font-size: 11px; color: #0284c7; margin-bottom: 8px; font-weight: 500;">
                            <i class="bi bi-geo-alt-fill me-1 text-danger"></i> ${institutionLabel}
                        </div>
                        <div style="margin-bottom: 6px; border-top: 1px solid #f1f5f9; pt-2;">
                            <div style="font-size: 11px; font-weight: 700; color: #334155; margin-bottom: 3px;">
                                <i class="bi bi-patch-check-fill text-success me-1"></i>Verified to Teach:
                            </div>
                            <div style="display: flex; flex-wrap: wrap;">${verifiedHtml}</div>
                        </div>
                        <div style="margin-bottom: 10px;">
                            <div style="font-size: 11px; font-weight: 700; color: #334155; margin-bottom: 3px;">
                                <i class="bi bi-book-half text-warning me-1"></i>Wants to Learn:
                            </div>
                            <div style="display: flex; flex-wrap: wrap;">${learningHtml}</div>
                        </div>
                        <button onclick="openSwapRequestModal(${p.id}, '${p.name.replace(/'/g, "\\'")}', ${JSON.stringify(teachSkillNames).replace(/"/g, '&quot;')})" 
                                class="btn btn-sm btn-primary w-100" style="font-size: 12px; font-weight: 600; border-radius: 6px;">
                            <i class="bi bi-arrow-left-right me-1"></i> Propose Skill Swap
                        </button>
                    </div>
                `;

                const marker = L.marker([p.lat, p.lng], { icon: markerIcon }).bindPopup(popupContent);
                markerLayerGroup.addLayer(marker);
            });

            // Auto-adjust view to fit markers smoothly
            if (city !== 'all' && data.center) {
                leafletMap.setView(data.center, 13);
            } else if (bounds.length > 1) {
                leafletMap.fitBounds(L.latLngBounds(bounds).pad(0.12));
            } else if (bounds.length === 1) {
                leafletMap.setView(bounds[0], 13);
            } else if (data.center) {
                leafletMap.setView(data.center, 12);
            }
        } else if (data.center) {
            leafletMap.setView(data.center, 12);
        }
    } catch (err) {
        console.warn('GIS marker load error:', err);
        if (countBadge) countBadge.textContent = 'Failed to load markers';
    }
}

// ==============================================================================
// Location Modal & Manual Selection Handling
// ==============================================================================

function openLocationModal() {
    const modalEl = document.getElementById('updateLocationModal');
    if (!modalEl) return;
    const modal = new bootstrap.Modal(modalEl);
    modal.show();
}

function handleInstitutionSelect(selectEl) {
    const customDiv = document.getElementById('customInstitutionDiv');
    const selectedOption = selectEl.options[selectEl.selectedIndex];

    if (selectEl.value === 'custom') {
        if (customDiv) customDiv.style.display = 'block';
        document.getElementById('modalLat').value = '';
        document.getElementById('modalLng').value = '';
    } else if (selectEl.value !== '') {
        if (customDiv) customDiv.style.display = 'none';
        const city = selectedOption.getAttribute('data-city');
        const state = selectedOption.getAttribute('data-state');
        const lat = selectedOption.getAttribute('data-lat');
        const lng = selectedOption.getAttribute('data-lng');

        const citySelect = document.getElementById('modalCitySelect');
        if (citySelect && city) citySelect.value = city;

        const stateInput = document.getElementById('modalStateInput');
        if (stateInput && state) stateInput.value = state;

        document.getElementById('modalLat').value = lat || '';
        document.getElementById('modalLng').value = lng || '';
    } else {
        if (customDiv) customDiv.style.display = 'none';
    }
}

async function handleLocationFormSubmit(event) {
    event.preventDefault();

    const instSelect = document.getElementById('modalInstitutionSelect');
    let institution = instSelect.value;
    if (institution === 'custom') {
        institution = document.getElementById('modalCustomInstitution').value.trim();
    }

    const city = document.getElementById('modalCitySelect').value;
    const state = document.getElementById('modalStateInput').value.trim();
    const shareMode = document.getElementById('modalShareModeSelect').value;
    const lat = document.getElementById('modalLat').value;
    const lng = document.getElementById('modalLng').value;

    const msgEl = document.getElementById('modalLocationMsg');
    const btnSave = document.getElementById('btnSaveLocation');

    if (btnSave) btnSave.disabled = true;
    if (msgEl) {
        msgEl.className = 'alert alert-info small py-2 px-3 mb-3';
        msgEl.textContent = 'Saving location...';
        msgEl.classList.remove('d-none');
    }

    try {
        const payload = {
            institution: institution,
            city: city,
            state: state,
            location_share_mode: shareMode,
            latitude: lat ? parseFloat(lat) : null,
            longitude: lng ? parseFloat(lng) : null
        };

        const res = await fetch('/api/update-location', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken()
            },
            body: JSON.stringify(payload)
        });

        const data = await res.json();

        if (res.ok && data.success) {
            if (msgEl) {
                msgEl.className = 'alert alert-success small py-2 px-3 mb-3';
                msgEl.textContent = 'Location successfully updated!';
            }
            setTimeout(() => {
                const modalEl = document.getElementById('updateLocationModal');
                const modal = bootstrap.Modal.getInstance(modalEl);
                if (modal) modal.hide();
                loadPeerMarkers();
            }, 750);
        } else {
            throw new Error(data.error || 'Failed to update location');
        }
    } catch (err) {
        if (msgEl) {
            msgEl.className = 'alert alert-danger small py-2 px-3 mb-3';
            msgEl.textContent = err.message || 'An error occurred while saving your location.';
        }
    } finally {
        if (btnSave) btnSave.disabled = false;
    }
}

// ==============================================================================
// Browser Geolocation With Explicit Consent
// ==============================================================================

function promptBrowserGeolocation() {
    if (!navigator.geolocation) {
        alert('Geolocation is not supported by your browser. Please select your campus manually.');
        openLocationModal();
        return;
    }

    // Open explicit consent modal
    const modalEl = document.getElementById('geoConsentModal');
    if (modalEl) {
        const modal = new bootstrap.Modal(modalEl);
        modal.show();
    } else {
        executeBrowserGeolocation();
    }
}

function handleGeoDenied(reason) {
    console.info('Geolocation permission not granted:', reason);
    const toastEl = document.getElementById('gisEmptyState');
    if (toastEl) {
        toastEl.className = 'alert alert-info py-2 px-3 mb-3 rounded-3';
        toastEl.innerHTML = `<strong>Note:</strong> Browser location permission was not granted. Please select your academic campus manually.`;
        toastEl.classList.remove('d-none');
    }
    openLocationModal();
}

function executeBrowserGeolocation() {
    // Hide consent modal if open
    const modalEl = document.getElementById('geoConsentModal');
    if (modalEl) {
        const modal = bootstrap.Modal.getInstance(modalEl);
        if (modal) modal.hide();
    }

    const countBadge = document.getElementById('mapPeerCountBadge');
    if (countBadge) {
        countBadge.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Detecting Campus...';
    }

    navigator.geolocation.getCurrentPosition(
        async (position) => {
            const rawLat = position.coords.latitude;
            const rawLng = position.coords.longitude;

            try {
                const res = await fetch('/api/update-location', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': getCsrfToken()
                    },
                    body: JSON.stringify({
                        latitude: rawLat,
                        longitude: rawLng,
                        location_share_mode: 'institution'
                    })
                });

                const data = await res.json();
                if (res.ok && data.success) {
                    // Update location display
                    const loc = data.location;
                    const locDisplay = document.getElementById('myLocationDisplay');
                    if (locDisplay) {
                        locDisplay.textContent = loc.institution ? `${loc.institution} • ${loc.city}` : `${loc.city}, ${loc.state}`;
                    }

                    // Refresh markers and center on newly snapped campus
                    await loadPeerMarkers();
                    if (loc.latitude && loc.longitude && leafletMap) {
                        leafletMap.setView([loc.latitude, loc.longitude], 14);
                    }
                } else {
                    throw new Error(data.error || 'Server rejected coordinates');
                }
            } catch (err) {
                console.warn('Geolocation update error:', err);
                alert(`Could not snap location: ${err.message}. Please select your campus manually.`);
                openLocationModal();
            }
        },
        (error) => {
            handleGeoDenied(error.message);
        },
        {
            enableHighAccuracy: true,
            timeout: 10000,
            maximumAge: 60000
        }
    );
}

// Initialize on DOM load
document.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('gisMapCanvas')) {
        initGisSkillMap();
    }
});
