/**
 * SkillGuide Core Client Application Logic (v2.0)
 * - XSS-safe HTML escaping for all dynamic MCQ / user content
 * - Automatic CSRF token header propagation on state-changing requests
 * - Randomized Technical MCQ Assessment Engine with server-backed timer
 * - Objective 10-Question 5-Domain Competency MCQ Workflow
 * - Verified 6-Stage Peer-to-Peer Skill Swap Lifecycle Controls
 * - Admin Dynamic Skill & Question Bank Manager
 */

function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') || '' : '';
}

async function apiFetch(url, options = {}) {
    const opts = { ...options };
    const method = (opts.method || 'GET').toUpperCase();
    const headers = { ...(opts.headers || {}) };
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
        const token = getCsrfToken();
        if (token) headers['X-CSRF-Token'] = token;
    }
    opts.headers = headers;
    return fetch(url, opts);
}

// Toast Notification Manager (XSS-safe)
function showToast(message, type = 'success', duration = 4200) {
    let shelf = document.getElementById('toastShelf');
    if (!shelf) {
        shelf = document.createElement('div');
        shelf.id = 'toastShelf';
        shelf.className = 'toast-shelf';
        document.body.appendChild(shelf);
    }

    const toast = document.createElement('div');
    toast.className = `toast-alert ${type}`;

    let iconClass = 'bi-check-circle-fill';
    if (type === 'error') iconClass = 'bi-exclamation-triangle-fill';
    else if (type === 'warning') iconClass = 'bi-info-circle-fill';

    toast.innerHTML = `
        <i class="bi ${iconClass} toast-icon"></i>
        <div class="toast-text">${escapeHtml(message)}</div>
    `;

    shelf.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transform = 'translateX(100%)';
        setTimeout(() => toast.remove(), 350);
    }, duration);
}

// Dark / Light Theme Manager
function initTheme() {
    const saved = localStorage.getItem('skillguide_theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    updateThemeIcon(saved);
}

function toggleTheme() {
    const current = document.documentElement.getAttribute('data-theme') || 'light';
    const next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('skillguide_theme', next);
    updateThemeIcon(next);
}

function updateThemeIcon(theme) {
    const btn = document.getElementById('themeToggleBtn');
    if (!btn) return;
    const icon = btn.querySelector('i');
    if (!icon) return;
    icon.className = theme === 'dark' ? 'bi bi-sun-fill' : 'bi bi-moon-stars-fill';
}

// Mobile Sidebar Drawer Toggle
function toggleSidebar() {
    const sidebar = document.querySelector('.sidebar');
    if (sidebar) sidebar.classList.toggle('mobile-open');
}

function formatTimer(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    const mins = Math.floor(s / 60);
    const secs = s % 60;
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

// -------------------------------------------------------------
// RESUME EXTRACTION (File Upload & Self-Reported Text)
// -------------------------------------------------------------
async function handleResumeUpload(event) {
    const fileInput = event.target;
    if (!fileInput.files || !fileInput.files[0]) return;

    const file = fileInput.files[0];
    if (file.size > 5 * 1024 * 1024) {
        showToast('File exceeds the maximum allowed size of 5 MB.', 'error');
        fileInput.value = '';
        return;
    }

    const formData = new FormData();
    formData.append('resume_file', file);

    const btn = document.getElementById('uploadResumeBtn');
    const originalText = btn ? btn.innerHTML : 'Choose File & Ingest';
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Validating & Extracting...';
    }

    try {
        const response = await apiFetch('/api/upload-resume', {
            method: 'POST',
            body: formData
        });
        const data = await response.json();

        if (!response.ok) {
            showToast(data.error || 'Failed to parse resume document.', 'error');
            return;
        }

        showToast(data.message || `Extracted ${data.count} resume skills!`, 'success');
        setTimeout(() => window.location.reload(), 1000);
    } catch (err) {
        showToast('Network error while uploading resume document.', 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = originalText;
        }
        fileInput.value = '';
    }
}

async function extractSkills() {
    const textarea = document.getElementById('resume') || document.getElementById('resumeTextarea');
    if (!textarea) return;
    const text = textarea.value.trim();
    if (!text) {
        showToast('Please paste or write your skills/resume text first.', 'warning');
        return;
    }

    const btn = document.getElementById('extractSkillsBtn');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Analyzing NLP...';
    }

    try {
        const response = await apiFetch('/api/extract-text-skills', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text })
        });
        const data = await response.json();

        if (!response.ok) {
            showToast(data.error || 'Extraction failed.', 'error');
            return;
        }

        showToast(data.message || `Recorded ${data.count} self-reported skills (Unverified).`, 'warning', 5000);
        setTimeout(() => window.location.reload(), 1000);
    } catch (err) {
        showToast('Network error while analyzing text.', 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="bi bi-cpu me-1"></i> Extract Skills via NLP';
        }
    }
}

async function resetSkills() {
    if (!confirm('Are you sure you want to clear your saved extracted and self-reported skills?')) return;
    try {
        const res = await apiFetch('/api/reset-skills', { method: 'POST' });
        if (res.ok) {
            showToast('Saved resume & self-reported skills cleared.', 'success');
            setTimeout(() => window.location.reload(), 700);
        }
    } catch (err) {
        showToast('Error resetting skills.', 'error');
    }
}

// -------------------------------------------------------------
// RANDOMIZED TECHNICAL MCQ ASSESSMENTS (DB-Backed + Shuffled)
// -------------------------------------------------------------
let activeTechAttempt = null;
let techCurrentIdx = 0;
let techSelectedAnswers = {};
let techSubmitted = false;
let techSubmitting = false;
let techTimerInterval = null;

function stopTechTimer() {
    if (techTimerInterval) {
        clearInterval(techTimerInterval);
        techTimerInterval = null;
    }
}

async function safeParseJson(res) {
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
        try {
            return await res.json();
        } catch (e) {
            return { error: `Invalid server response (HTTP ${res.status}).` };
        }
    }
    const raw = await res.text();
    if (res.status === 401) return { error: 'Your session expired. Please sign in again.' };
    if (res.status === 403) return { error: 'Security verification failed (CSRF/permission). Please refresh the page and try again.' };
    return { error: raw ? `Unexpected server error (HTTP ${res.status}).` : `Request failed with status ${res.status}.` };
}

function lockTechAssessmentInputs() {
    const form = document.getElementById('techAssessmentForm');
    if (form) {
        form.querySelectorAll('input[type="radio"]').forEach(inp => {
            inp.disabled = true;
        });
    }
    const prevBtn = document.getElementById('techPrevBtn');
    const nextBtn = document.getElementById('techNextBtn');
    const submitBtn = document.getElementById('submitTechAssessmentBtn');
    if (prevBtn) prevBtn.disabled = true;
    if (nextBtn) nextBtn.disabled = true;
    if (submitBtn) submitBtn.disabled = true;
}

function renderCurrentTechQuestion() {
    if (!activeTechAttempt || !activeTechAttempt.questions || !activeTechAttempt.questions.length) return;

    const form = document.getElementById('techAssessmentForm');
    const progressWrap = document.getElementById('techAssessmentProgressWrap');
    const qCounter = document.getElementById('techQuestionCounter');
    const aCounter = document.getElementById('techAnsweredCounter');
    const progBar = document.getElementById('techProgressBar');
    const navPills = document.getElementById('techQuestionNavPills');
    const prevBtn = document.getElementById('techPrevBtn');
    const nextBtn = document.getElementById('techNextBtn');

    const total = activeTechAttempt.questions.length;
    const q = activeTechAttempt.questions[techCurrentIdx];
    const answeredCount = Object.keys(techSelectedAnswers).length;
    const pct = Math.round((answeredCount / total) * 100);

    if (progressWrap) progressWrap.classList.remove('d-none');
    if (qCounter) qCounter.textContent = `Question ${techCurrentIdx + 1} of ${total}`;
    if (aCounter) aCounter.textContent = `${answeredCount} of ${total} answered`;
    if (progBar) {
        progBar.style.width = `${pct}%`;
        progBar.setAttribute('aria-valuenow', String(pct));
    }

    if (navPills) {
        navPills.innerHTML = activeTechAttempt.questions.map((item, idx) => {
            const isCurrent = idx === techCurrentIdx;
            const isAnswered = Boolean(techSelectedAnswers[String(item.question_id)]);
            const btnCls = isCurrent
                ? 'btn-primary'
                : (isAnswered ? 'btn-success' : 'btn-outline-secondary');
            return `<button type="button" class="btn btn-sm ${btnCls} py-0 px-2" ${techSubmitted ? 'disabled' : ''} onclick="goToTechQuestion(${idx})" title="Question ${idx + 1}">${idx + 1}</button>`;
        }).join('');
    }

    const chosenKey = techSelectedAnswers[String(q.question_id)] || '';
    form.innerHTML = `
        <div class="question-block mb-0" id="techQ_${q.order}">
            <div class="question-header">
                <span class="question-badge">${techCurrentIdx + 1}</span>
                <span class="question-title-text">${escapeHtml(q.text)}</span>
                <span class="question-cat-tag">${escapeHtml(q.topic || q.difficulty || 'MCQ')}</span>
            </div>
            <div class="mcq-options-grid">
                ${q.options.map((opt) => {
                    const checked = chosenKey === opt.key ? 'checked' : '';
                    const disabled = (techSubmitted || techSubmitting) ? 'disabled' : '';
                    return `
                        <label class="mcq-option-label ${chosenKey === opt.key ? 'border-primary bg-primary-subtle bg-opacity-25' : ''}">
                            <input type="radio" name="tech_q_${q.question_id}" value="${escapeHtml(opt.key)}" ${checked} ${disabled} onchange="selectTechOption(${q.question_id}, this.value)">
                            <span>${escapeHtml(opt.text)}</span>
                        </label>
                    `;
                }).join('')}
            </div>
        </div>
    `;

    if (prevBtn) {
        prevBtn.classList.remove('d-none');
        prevBtn.disabled = techSubmitted || techSubmitting || techCurrentIdx <= 0;
    }
    if (nextBtn) {
        nextBtn.classList.remove('d-none');
        nextBtn.disabled = techSubmitted || techSubmitting || techCurrentIdx >= total - 1;
    }
}

function selectTechOption(questionId, optionKey) {
    if (techSubmitted || techSubmitting) return;
    techSelectedAnswers[String(questionId)] = optionKey;
    renderCurrentTechQuestion();
}

function navigateTechQuestion(delta) {
    if (!activeTechAttempt || techSubmitted || techSubmitting) return;
    const total = activeTechAttempt.questions.length;
    const nextIdx = techCurrentIdx + delta;
    if (nextIdx >= 0 && nextIdx < total) {
        techCurrentIdx = nextIdx;
        renderCurrentTechQuestion();
    }
}

function goToTechQuestion(idx) {
    if (!activeTechAttempt || techSubmitted || techSubmitting) return;
    if (idx >= 0 && idx < activeTechAttempt.questions.length) {
        techCurrentIdx = idx;
        renderCurrentTechQuestion();
    }
}

async function startTechnicalAssessment(skillIdOrName, displayName = null, swapRequestId = null) {
    const modal = document.getElementById('techAssessmentModal');
    const form = document.getElementById('techAssessmentForm');
    const resultBox = document.getElementById('techAssessmentResultBox');
    const noticeBox = document.getElementById('techAssessmentNotice');
    const progressWrap = document.getElementById('techAssessmentProgressWrap');
    const prevBtn = document.getElementById('techPrevBtn');
    const nextBtn = document.getElementById('techNextBtn');
    const title = document.getElementById('techAssessmentModalTitle');
    const subtitle = document.getElementById('techAssessmentModalSubtitle');
    const submitBtn = document.getElementById('submitTechAssessmentBtn');
    const timerBadge = document.getElementById('techAssessmentTimerBadge');
    const timerText = document.getElementById('techAssessmentTimerText');

    if (!modal || !form) {
        showToast('Assessment dialog could not be initialized. Please refresh the page.', 'error');
        return;
    }

    stopTechTimer();
    activeTechAttempt = null;
    techCurrentIdx = 0;
    techSelectedAnswers = {};
    techSubmitted = false;
    techSubmitting = false;

    if (resultBox) {
        resultBox.classList.add('d-none');
        resultBox.innerHTML = '';
    }
    if (noticeBox) {
        noticeBox.classList.add('d-none');
        noticeBox.textContent = '';
    }
    if (progressWrap) progressWrap.classList.add('d-none');
    if (prevBtn) prevBtn.classList.add('d-none');
    if (nextBtn) nextBtn.classList.add('d-none');

    form.classList.remove('d-none');
    if (submitBtn) {
        submitBtn.classList.remove('d-none');
        submitBtn.disabled = true;
        submitBtn.innerHTML = 'Submit Assessment';
    }
    if (timerBadge) {
        timerBadge.className = 'badge bg-warning-subtle text-warning-emphasis border border-warning-subtle d-none';
    }

    const labelName = displayName || String(skillIdOrName);
    title.innerHTML = `<i class="bi bi-patch-check-fill text-primary me-2"></i> ${escapeHtml(labelName)} Technical Verification`;
    subtitle.textContent = swapRequestId
        ? 'Peer Skill Swap verification test — server-graded with randomized questions and shuffled options.'
        : 'Randomized server-graded assessment. Correct answers are never sent before submission.';
    form.innerHTML = '<div class="text-center py-5"><div class="spinner-border text-primary" role="status"></div><p class="mt-2 text-muted">Generating randomized question set...</p></div>';

    if (typeof bootstrap !== 'undefined' && bootstrap.Modal) {
        bootstrap.Modal.getOrCreateInstance(modal).show();
    } else {
        showToast('UI framework failed to load. Please check internet connection and refresh.', 'error');
        return;
    }

    const payload = {};
    if (typeof skillIdOrName === 'number' || /^\d+$/.test(String(skillIdOrName))) {
        payload.skill_id = Number(skillIdOrName);
    } else {
        payload.skill = String(skillIdOrName);
    }
    if (swapRequestId) payload.swap_request_id = Number(swapRequestId);

    try {
        const res = await apiFetch('/api/assessments/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await safeParseJson(res);
        if (!res.ok) {
            const errMsg = data.error || 'Unable to start technical assessment.';
            form.innerHTML = `<div class="alert alert-danger mb-0"><i class="bi bi-exclamation-triangle-fill me-2"></i>${escapeHtml(errMsg)}</div>`;
            showToast(errMsg, 'error');
            return;
        }

        if (!data.questions || !data.questions.length) {
            const emptyMsg = `No active questions are available for ${data.skill || labelName}.`;
            form.innerHTML = `<div class="alert alert-warning mb-0">${escapeHtml(emptyMsg)}</div>`;
            showToast(emptyMsg, 'warning');
            return;
        }

        activeTechAttempt = data;
        techCurrentIdx = 0;
        techSelectedAnswers = {};

        title.innerHTML = `<i class="bi bi-patch-check-fill text-primary me-2"></i> ${escapeHtml(data.skill)} Technical Verification`;
        subtitle.textContent = `${data.total_questions} randomized MCQs • Passing threshold: ${data.passing_score}% • Attempt ${data.attempt_id.slice(0, 8)}`;

        if (data.pool_notice && noticeBox) {
            noticeBox.textContent = data.pool_notice;
            noticeBox.classList.remove('d-none');
        }

        renderCurrentTechQuestion();
        if (submitBtn) submitBtn.disabled = false;

        // Start server-aligned countdown timer
        if (timerBadge && timerText && data.time_limit_seconds) {
            let remaining = data.time_limit_seconds;
            timerText.textContent = formatTimer(remaining);
            timerBadge.classList.remove('d-none');
            techTimerInterval = setInterval(() => {
                remaining -= 1;
                timerText.textContent = formatTimer(remaining);
                if (remaining <= 120 && remaining > 0) {
                    timerBadge.className = 'badge bg-danger text-white border border-danger';
                }
                if (remaining <= 0) {
                    stopTechTimer();
                    techSubmitted = true;
                    lockTechAssessmentInputs();
                    timerText.textContent = 'Expired';
                    showToast('Assessment time limit expired. Please close and start a new attempt.', 'error', 6000);
                }
            }, 1000);
        }
    } catch (err) {
        const netMsg = 'Network error starting assessment attempt. Please verify the server is running.';
        form.innerHTML = `<div class="alert alert-danger mb-0">${escapeHtml(netMsg)}</div>`;
        showToast(netMsg, 'error');
    }
}

async function submitTechnicalAssessmentModal() {
    const form = document.getElementById('techAssessmentForm');
    const resultBox = document.getElementById('techAssessmentResultBox');
    const progressWrap = document.getElementById('techAssessmentProgressWrap');
    const prevBtn = document.getElementById('techPrevBtn');
    const nextBtn = document.getElementById('techNextBtn');
    const submitBtn = document.getElementById('submitTechAssessmentBtn');
    if (!form || !activeTechAttempt) return;

    // Prevent duplicate or post-submission edits/calls
    if (techSubmitted || techSubmitting) {
        showToast('This assessment attempt has already been submitted.', 'warning');
        return;
    }

    // Verify all questions answered; jump directly to first unanswered question
    for (let idx = 0; idx < activeTechAttempt.questions.length; idx++) {
        const q = activeTechAttempt.questions[idx];
        if (!techSelectedAnswers[String(q.question_id)]) {
            techCurrentIdx = idx;
            renderCurrentTechQuestion();
            showToast(`Please answer Question ${idx + 1} of ${activeTechAttempt.questions.length} before submitting.`, 'warning');
            return;
        }
    }

    techSubmitting = true;
    lockTechAssessmentInputs();
    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Grading on Server...';
    }

    try {
        const res = await apiFetch(`/api/assessments/attempt/${encodeURIComponent(activeTechAttempt.attempt_id)}/submit`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ answers: techSelectedAnswers })
        });
        const data = await safeParseJson(res);

        if (!res.ok) {
            techSubmitting = false;
            if (res.status === 409 || res.status === 410) {
                techSubmitted = true;
                stopTechTimer();
                lockTechAssessmentInputs();
            } else {
                renderCurrentTechQuestion();
                if (submitBtn) {
                    submitBtn.disabled = false;
                    submitBtn.innerHTML = 'Submit Assessment';
                }
            }
            showToast(data.error || 'Submission failed.', 'error');
            return;
        }

        techSubmitted = true;
        techSubmitting = false;
        stopTechTimer();
        lockTechAssessmentInputs();
        showToast(data.message || `Score: ${data.score}%`, data.passed ? 'success' : 'warning', 5500);

        if (resultBox) {
            form.classList.add('d-none');
            if (progressWrap) progressWrap.classList.add('d-none');
            if (prevBtn) prevBtn.classList.add('d-none');
            if (nextBtn) nextBtn.classList.add('d-none');
            if (submitBtn) submitBtn.classList.add('d-none');

            const bannerCls = data.passed ? 'alert-success' : 'alert-warning';
            resultBox.innerHTML = `
                <div class="alert ${bannerCls} mb-3">
                    <div class="d-flex justify-content-between align-items-center flex-wrap gap-2">
                        <div>
                            <h5 class="fw-bold mb-1">${escapeHtml(data.skill)}: ${data.score}% (${data.correct}/${data.total})</h5>
                            <div class="small">${escapeHtml(data.message)}</div>
                        </div>
                        <span class="badge ${data.passed ? 'bg-success' : 'bg-danger'} fs-6 px-3 py-2">
                            ${data.passed ? 'PASSED • ' + escapeHtml(data.level) : 'NOT VERIFIED'}
                        </span>
                    </div>
                </div>
                <div class="d-flex flex-column gap-2 mb-3">
                    ${(data.feedback || []).map(fb => `
                        <div class="p-3 border rounded-3 ${fb.is_correct ? 'border-success bg-success-subtle bg-opacity-25' : 'border-danger bg-danger-subtle bg-opacity-25'} small">
                            <div class="fw-bold mb-1">Q${fb.order}. ${escapeHtml(fb.question)}</div>
                            <div>Your answer: <strong>${escapeHtml(fb.selected_text)}</strong> ${fb.is_correct ? '<span class="text-success ms-1"><i class="bi bi-check-circle-fill"></i> Correct</span>' : '<span class="text-danger ms-1"><i class="bi bi-x-circle-fill"></i> Incorrect</span>'}</div>
                            ${!fb.is_correct ? `<div>Correct answer: <strong class="text-success">${escapeHtml(fb.correct_text)}</strong></div>` : ''}
                            ${fb.explanation ? `<div class="text-muted mt-1"><i class="bi bi-info-circle me-1"></i>${escapeHtml(fb.explanation)}</div>` : ''}
                        </div>
                    `).join('')}
                </div>
                <div class="text-end">
                    <button type="button" class="btn btn-primary" onclick="window.location.reload()">Done & Refresh Status</button>
                </div>
            `;
            resultBox.classList.remove('d-none');
        } else {
            setTimeout(() => window.location.reload(), 1200);
        }
    } catch (err) {
        techSubmitting = false;
        renderCurrentTechQuestion();
        showToast('Network error submitting assessment.', 'error');
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.innerHTML = 'Submit Assessment';
        }
    }
}

function closeTechnicalAssessment() {
    stopTechTimer();
    const modalEl = document.getElementById('techAssessmentModal');
    if (modalEl) {
        const bsModal = bootstrap.Modal.getInstance(modalEl);
        if (bsModal) bsModal.hide();
    }
}

// -------------------------------------------------------------
// OBJECTIVE 10-QUESTION 5-DOMAIN COMPETENCY MCQ ASSESSMENT
// -------------------------------------------------------------
let activeCompetencyAttempt = null;
let competencyTimerInterval = null;

function stopCompetencyTimer() {
    if (competencyTimerInterval) {
        clearInterval(competencyTimerInterval);
        competencyTimerInterval = null;
    }
}

async function startCompetencyAssessment() {
    const launchBox = document.getElementById('competencyLaunchBox');
    const activeBox = document.getElementById('competencyActiveBox');
    const resultBox = document.getElementById('competencyResultBox');
    const form = document.getElementById('competencyMcqForm');
    const btn = document.getElementById('startCompetencyBtn');
    const timerText = document.getElementById('competencyTimerText');

    if (!form || !activeBox) return;

    stopCompetencyTimer();
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Preparing 10 MCQs...';
    }

    try {
        const res = await apiFetch('/api/competency/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Could not start 5-domain competency assessment.', 'error');
            return;
        }

        activeCompetencyAttempt = data;
        if (launchBox) launchBox.classList.add('d-none');
        if (resultBox) {
            resultBox.classList.add('d-none');
            resultBox.innerHTML = '';
        }
        activeBox.classList.remove('d-none');

        form.innerHTML = data.questions.map((q) => `
            <div class="question-block" id="compQ_${q.order}">
                <div class="question-header">
                    <span class="question-badge">${q.order}</span>
                    <span class="question-title-text">${escapeHtml(q.text)}</span>
                    <span class="question-cat-tag">${escapeHtml(q.domain)}</span>
                </div>
                <div class="mcq-options-grid">
                    ${q.options.map((opt) => `
                        <label class="mcq-option-label">
                            <input type="radio" name="comp_q_${q.question_id}" value="${escapeHtml(opt.key)}" required>
                            <span>${escapeHtml(opt.text)}</span>
                        </label>
                    `).join('')}
                </div>
            </div>
        `).join('');

        let remaining = data.time_limit_seconds || 1200;
        if (timerText) timerText.textContent = formatTimer(remaining);
        competencyTimerInterval = setInterval(() => {
            remaining -= 1;
            if (timerText) timerText.textContent = formatTimer(remaining);
            if (remaining <= 0) {
                stopCompetencyTimer();
                showToast('Competency assessment timer expired.', 'warning');
            }
        }, 1000);
    } catch (err) {
        showToast('Network error starting competency assessment.', 'error');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="bi bi-play-circle-fill me-1"></i> Start 10-Question Competency MCQ';
        }
    }
}

function cancelCompetencyAttemptUI() {
    if (!confirm('Cancel this competency assessment attempt? Unsubmitted progress will be lost.')) return;
    stopCompetencyTimer();
    activeCompetencyAttempt = null;
    const launchBox = document.getElementById('competencyLaunchBox');
    const activeBox = document.getElementById('competencyActiveBox');
    if (activeBox) activeBox.classList.add('d-none');
    if (launchBox) launchBox.classList.remove('d-none');
}

async function submitCompetencyAssessment() {
    const form = document.getElementById('competencyMcqForm');
    const activeBox = document.getElementById('competencyActiveBox');
    const resultBox = document.getElementById('competencyResultBox');
    const submitBtn = document.getElementById('submitCompetencyBtn');

    if (!form || !activeCompetencyAttempt) return;

    const answers = {};
    for (const q of activeCompetencyAttempt.questions) {
        const checked = form.querySelector(`input[name="comp_q_${q.question_id}"]:checked`);
        if (!checked) {
            showToast(`Please answer question #${q.order} (${q.domain}).`, 'warning');
            const qEl = document.getElementById(`compQ_${q.order}`);
            if (qEl) qEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
            return;
        }
        answers[String(q.question_id)] = checked.value;
    }

    if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Calculating Domain Scores...';
    }

    try {
        const res = await apiFetch(`/api/competency/${encodeURIComponent(activeCompetencyAttempt.attempt_id)}/submit`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ answers })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Submission failed.', 'error');
            return;
        }

        stopCompetencyTimer();
        showToast(data.message || `Overall Competency Score: ${data.overall}%`, 'success', 5000);

        const liveScoreEl = document.getElementById('liveAssessmentScoreDisplay');
        if (liveScoreEl) {
            liveScoreEl.className = 'fs-4 fw-bold text-primary';
            liveScoreEl.textContent = `${data.overall}%`;
        }

        if (activeBox) activeBox.classList.add('d-none');
        if (resultBox) {
            const domainCards = Object.entries(data.domain_details || {}).map(([dom, st]) => `
                <div class="col-6 col-md">
                    <div class="p-2 border rounded-3 bg-white text-center h-100">
                        <div class="small text-muted">${escapeHtml(dom)}</div>
                        <div class="fw-bold fs-5 text-primary">${st.score}%</div>
                        <div class="text-muted" style="font-size: 0.72rem;">${st.correct}/${st.total} correct</div>
                    </div>
                </div>
            `).join('');

            resultBox.innerHTML = `
                <div class="alert alert-primary mb-3">
                    <h5 class="fw-bold mb-1">Objective 5-Domain Result: ${data.overall}% (${data.correct}/${data.total})</h5>
                    <div class="small">Domain scores have been persisted to your Dashboard, Career Guidance, and Assessment Report.</div>
                </div>
                <div class="row g-2 mb-3">${domainCards}</div>
                <div class="d-flex flex-column gap-2 mb-3">
                    ${(data.feedback || []).map(fb => `
                        <div class="p-3 border rounded-3 ${fb.is_correct ? 'border-success bg-success-subtle bg-opacity-25' : 'border-danger bg-danger-subtle bg-opacity-25'} small">
                            <div class="d-flex justify-content-between mb-1">
                                <strong>Q${fb.order}. ${escapeHtml(fb.question)}</strong>
                                <span class="badge bg-light text-dark border ms-2">${escapeHtml(fb.domain)}</span>
                            </div>
                            <div>Your answer: <strong>${escapeHtml(fb.selected_text)}</strong> ${fb.is_correct ? '<span class="text-success ms-1">Correct</span>' : '<span class="text-danger ms-1">Incorrect</span>'}</div>
                            ${!fb.is_correct ? `<div>Correct answer: <strong class="text-success">${escapeHtml(fb.correct_text)}</strong></div>` : ''}
                            ${fb.explanation ? `<div class="text-muted mt-1">${escapeHtml(fb.explanation)}</div>` : ''}
                        </div>
                    `).join('')}
                </div>
                <div class="text-end">
                    <button type="button" class="btn btn-primary" onclick="window.location.reload()">Refresh Assessment Summary</button>
                </div>
            `;
            resultBox.classList.remove('d-none');
        }
    } catch (err) {
        showToast('Network error submitting competency assessment.', 'error');
    } finally {
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.innerHTML = '<i class="bi bi-check2-all me-1"></i> Submit Competency Assessment';
        }
    }
}

// -------------------------------------------------------------
// CAREER & ROADMAP INTERACTION
// -------------------------------------------------------------
async function setTargetCareerGoal(careerName) {
    try {
        const res = await apiFetch('/api/set-career-goal', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ career_name: careerName })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Failed to set target role.', 'error');
            return;
        }
        showToast(data.message || `Target career set to ${careerName}!`, 'success');
        setTimeout(() => window.location.reload(), 800);
    } catch (err) {
        showToast('Network error setting career goal.', 'error');
    }
}

async function updateRoadmapMilestone(careerName, stepId, newStatus) {
    try {
        const res = await apiFetch('/api/update-roadmap-step', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                career_name: careerName,
                step_id: stepId,
                status: newStatus
            })
        });
        const data = await res.json();

        if (!res.ok) {
            showToast(data.error || 'Failed to update milestone status.', 'error');
            return;
        }

        showToast(data.message || `Milestone updated to ${data.status}!`, 'success', 4500);
        const badgeEl = document.getElementById(`stepBadge_${stepId}`);
        if (badgeEl) {
            badgeEl.textContent = `Learning: ${data.status}`;
            badgeEl.className = `badge ${data.status === 'Learning Completed' ? 'bg-success' : (data.status === 'In Progress' ? 'bg-warning text-dark' : 'bg-secondary')}`;
        }
        const progBar = document.getElementById('roadmapProgressBar');
        if (progBar) progBar.style.width = `${data.completion_pct}%`;
        const pctEl = document.getElementById('roadmapCompletionPct');
        if (pctEl) pctEl.textContent = `${data.completion_pct}%`;
    } catch (err) {
        showToast('Network error updating milestone.', 'error');
    }
}

// -------------------------------------------------------------
// PEER-TO-PEER SKILL SWAP LIFECYCLE WORKFLOW
// -------------------------------------------------------------
async function addLearningSkills() {
    const input = document.getElementById('learningInput');
    if (!input || !input.value.trim()) {
        showToast('Enter a skill name to add to your learning goals.', 'warning');
        return;
    }

    try {
        const res = await apiFetch('/api/learning-skills', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skills: input.value })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Failed to add learning skills.', 'error');
            return;
        }
        showToast(data.message || 'Learning skill added!', 'success');
        input.value = '';
        setTimeout(() => window.location.reload(), 700);
    } catch (err) {
        showToast('Network error updating learning skills.', 'error');
    }
}

async function removeLearningSkill(skill) {
    try {
        const res = await apiFetch('/api/remove-learning-skill', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill })
        });
        const data = await res.json();
        if (data.success) {
            showToast(`Removed ${skill} from learning goals.`, 'info');
            setTimeout(() => window.location.reload(), 600);
        }
    } catch (err) {
        showToast('Error removing learning skill.', 'error');
    }
}

async function clearLearningSkills() {
    if (!confirm('Clear all skills you want to learn?')) return;
    try {
        await apiFetch('/api/reset-learning-skills', { method: 'POST' });
        showToast('Learning skills cleared.', 'success');
        setTimeout(() => window.location.reload(), 600);
    } catch (err) {
        showToast('Error resetting learning skills.', 'error');
    }
}

function openSwapRequestModal(peerId, peerName, peerTeachSkills, myVerifiedSkills = []) {
    const modalEl = document.getElementById('swapRequestModal');
    if (!modalEl) return;

    document.getElementById('modalPeerName').textContent = peerName;
    document.getElementById('modalPeerId').value = peerId;

    const learnSelect = document.getElementById('modalLearnSkillSelect');
    if (learnSelect) {
        learnSelect.innerHTML = (peerTeachSkills && peerTeachSkills.length)
            ? peerTeachSkills.map(s => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join('')
            : '<option value="">No verified skills available</option>';
    }

    const teachSelect = document.getElementById('modalTeachSkillSelect');
    if (teachSelect) {
        const opts = ['<option value="Peer Study Support">Peer Study Support (No Verified Skill Required)</option>'];
        (myVerifiedSkills || []).forEach(s => {
            opts.push(`<option value="${escapeHtml(s)}">${escapeHtml(s)} (Verified)</option>`);
        });
        teachSelect.innerHTML = opts.join('');
    }

    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

async function submitSwapRequestForm() {
    const receiverId = document.getElementById('modalPeerId').value;
    const learnSkill = document.getElementById('modalLearnSkillSelect').value;
    const teachSkill = document.getElementById('modalTeachSkillSelect').value;
    const notes = document.getElementById('modalSwapNotes').value;

    try {
        const res = await apiFetch('/api/request-swap', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                receiver_id: receiverId,
                learn_skill: learnSkill,
                teach_skill: teachSkill,
                notes: notes
            })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Failed to submit exchange proposal.', 'error');
            return;
        }
        showToast(data.message || 'Skill Swap request sent!', 'success');
        const modalEl = document.getElementById('swapRequestModal');
        if (modalEl) bootstrap.Modal.getInstance(modalEl)?.hide();
        setTimeout(() => window.location.reload(), 900);
    } catch (err) {
        showToast('Network error submitting exchange request.', 'error');
    }
}

async function respondSwapRequest(swapId, action) {
    const confirmMsg = action === 'reject'
        ? 'Decline this Skill Swap request?'
        : (action === 'cancel' ? 'Cancel this Skill Swap request?' : null);
    if (confirmMsg && !confirm(confirmMsg)) return;

    try {
        const res = await apiFetch(`/api/swaps/${swapId}/respond`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Action failed.', 'error');
            return;
        }
        showToast(data.message, 'success');
        setTimeout(() => window.location.reload(), 800);
    } catch (err) {
        showToast('Network error updating swap request.', 'error');
    }
}

function openSwapSessionModal(swapId, skillName) {
    const modalEl = document.getElementById('swapSessionModal');
    if (!modalEl) return;
    document.getElementById('sessionSwapId').value = swapId;
    document.getElementById('sessionSkillLabel').textContent = skillName;
    const today = new Date().toISOString().split('T')[0];
    document.getElementById('sessionDateInput').value = today;
    document.getElementById('sessionTimeInput').value = '16:00';
    document.getElementById('sessionNotesInput').value = '';
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

async function submitSwapSessionConfirmation() {
    const swapId = document.getElementById('sessionSwapId').value;
    const scheduledDate = document.getElementById('sessionDateInput').value;
    const scheduledTime = document.getElementById('sessionTimeInput').value;
    const teachingNotes = document.getElementById('sessionNotesInput').value;

    if (!scheduledDate || !scheduledTime) {
        showToast('Please enter session date and time.', 'warning');
        return;
    }

    try {
        const res = await apiFetch(`/api/swaps/${swapId}/session`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                scheduled_date: scheduledDate,
                scheduled_time: scheduledTime,
                teaching_notes: teachingNotes,
                confirm_completed: true
            })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Could not confirm session.', 'error');
            return;
        }
        showToast(data.message, 'success');
        bootstrap.Modal.getInstance(document.getElementById('swapSessionModal'))?.hide();
        setTimeout(() => window.location.reload(), 900);
    } catch (err) {
        showToast('Network error confirming teaching session.', 'error');
    }
}

async function unlockSwapAssessment(swapId) {
    try {
        const res = await apiFetch(`/api/swaps/${swapId}/unlock-assessment`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Unable to unlock assessment.', 'error');
            return;
        }
        showToast(data.message, 'success');
        setTimeout(() => window.location.reload(), 800);
    } catch (err) {
        showToast('Network error unlocking assessment.', 'error');
    }
}

function startSwapAssessment(swapId, skillName) {
    startTechnicalAssessment(skillName, skillName, swapId);
}

async function approveSwapCompletion(swapId) {
    if (!confirm('Approve completion of this Skill Swap? This will promote the learner\'s skill to Mentor-Verified and award Skill Swap points.')) return;
    try {
        const res = await apiFetch(`/api/swaps/${swapId}/approve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ review_note: 'Mentor reviewed passing score and approved completion.' })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Approval rejected.', 'error');
            return;
        }
        showToast(data.message, 'success', 5000);
        setTimeout(() => window.location.reload(), 1000);
    } catch (err) {
        showToast('Network error approving completion.', 'error');
    }
}

async function openSwapHistoryModal(swapId) {
    const modalEl = document.getElementById('swapHistoryModal');
    const body = document.getElementById('swapHistoryBody');
    if (!modalEl || !body) return;
    body.innerHTML = '<div class="text-center py-4"><div class="spinner-border text-primary"></div></div>';
    bootstrap.Modal.getOrCreateInstance(modalEl).show();

    try {
        const res = await apiFetch(`/api/swaps/${swapId}/history`);
        const data = await res.json();
        if (!res.ok) {
            body.innerHTML = `<div class="alert alert-danger">${escapeHtml(data.error || 'Failed to load history.')}</div>`;
            return;
        }

        const sessionsHtml = (data.sessions || []).length
            ? data.sessions.map(s => `
                <li class="list-group-item small">
                    <strong>${escapeHtml(s.scheduled_date)} ${escapeHtml(s.scheduled_time)}</strong>
                    ${s.confirmed_by_mentor ? '<span class="badge bg-success ms-1">Mentor Confirmed</span>' : '<span class="badge bg-warning text-dark ms-1">Pending Confirmation</span>'}
                    <div class="text-muted">${escapeHtml(s.teaching_notes || 'No notes provided')}</div>
                </li>
            `).join('')
            : '<li class="list-group-item small text-muted">No teaching sessions recorded yet.</li>';

        const assessHtml = (data.assessments || []).length
            ? data.assessments.map(a => `
                <li class="list-group-item small d-flex justify-content-between align-items-center">
                    <span>Attempt <code>${escapeHtml((a.attempt_uuid || '').slice(0, 8))}</code> &bull; ${escapeHtml(a.submitted_at.replace('T', ' '))}</span>
                    <span class="badge ${a.passed ? 'bg-success' : 'bg-danger'}">${a.score}% (${a.passed ? 'PASSED' : 'FAILED'})</span>
                </li>
            `).join('')
            : '<li class="list-group-item small text-muted">No assessment attempts submitted yet.</li>';

        const historyHtml = (data.history || []).map(h => `
            <li class="list-group-item small">
                <div class="d-flex justify-content-between">
                    <span><strong>${escapeHtml(h.actor_name)}</strong>: ${h.from_status ? escapeHtml(h.from_status) + ' &rarr; ' : ''}<span class="badge bg-primary-subtle text-primary">${escapeHtml(h.to_status)}</span></span>
                    <span class="text-muted">${escapeHtml(h.created_at.replace('T', ' '))}</span>
                </div>
                ${h.note ? `<div class="text-muted mt-1">${escapeHtml(h.note)}</div>` : ''}
            </li>
        `).join('');

        body.innerHTML = `
            <h6 class="fw-bold small text-uppercase text-muted mb-2">Teaching Sessions</h6>
            <ul class="list-group mb-3">${sessionsHtml}</ul>
            <h6 class="fw-bold small text-uppercase text-muted mb-2">Verification Assessments</h6>
            <ul class="list-group mb-3">${assessHtml}</ul>
            <h6 class="fw-bold small text-uppercase text-muted mb-2">Status Change Audit Trail</h6>
            <ul class="list-group">${historyHtml || '<li class="list-group-item small text-muted">No history entries.</li>'}</ul>
        `;
    } catch (err) {
        body.innerHTML = '<div class="alert alert-danger">Network error loading audit history.</div>';
    }
}

// -------------------------------------------------------------
// ADMIN DYNAMIC SKILL & QUESTION BANK MANAGER
// -------------------------------------------------------------
let currentAdminSkillId = null;
let currentAdminSkillName = '';

function openAdminSkillModal(skillObj = null) {
    const modalEl = document.getElementById('adminSkillModal');
    if (!modalEl) return;
    document.getElementById('adminSkillModalTitle').textContent = skillObj ? `Edit Skill: ${skillObj.name}` : 'Add Technical Skill';
    document.getElementById('adminSkillIdInput').value = skillObj ? skillObj.id : '';
    document.getElementById('adminSkillNameInput').value = skillObj ? skillObj.name : '';
    document.getElementById('adminSkillCategoryInput').value = skillObj ? skillObj.category : 'Programming';
    document.getElementById('adminSkillPassInput').value = skillObj ? skillObj.passing_score : 60;
    document.getElementById('adminSkillDescInput').value = skillObj ? (skillObj.description || '') : '';
    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

async function saveAdminSkill() {
    const id = document.getElementById('adminSkillIdInput').value;
    const payload = {
        name: document.getElementById('adminSkillNameInput').value.trim(),
        category: document.getElementById('adminSkillCategoryInput').value,
        passing_score: Number(document.getElementById('adminSkillPassInput').value || 60),
        description: document.getElementById('adminSkillDescInput').value.trim()
    };
    if (!payload.name) {
        showToast('Skill name is required.', 'warning');
        return;
    }

    const url = id ? `/api/admin/skills/${id}` : '/api/admin/skills';
    const method = id ? 'PUT' : 'POST';

    try {
        const res = await apiFetch(url, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Failed to save skill.', 'error');
            return;
        }
        showToast(data.message || 'Skill saved!', 'success');
        bootstrap.Modal.getInstance(document.getElementById('adminSkillModal'))?.hide();
        setTimeout(() => window.location.reload(), 700);
    } catch (err) {
        showToast('Network error saving skill.', 'error');
    }
}

async function toggleAdminSkill(skillId) {
    try {
        const res = await apiFetch(`/api/admin/skills/${skillId}/toggle`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Toggle failed.', 'error');
            return;
        }
        showToast(data.message || 'Skill status updated.', 'success');
        setTimeout(() => window.location.reload(), 600);
    } catch (err) {
        showToast('Network error toggling skill.', 'error');
    }
}

async function loadAdminSkillQuestions(skillId, skillName) {
    currentAdminSkillId = skillId;
    currentAdminSkillName = skillName;
    const panel = document.getElementById('adminQuestionsPanel');
    const titleEl = document.getElementById('adminQuestionsTitle');
    const listEl = document.getElementById('adminQuestionsList');
    if (!panel || !listEl) return;

    panel.classList.remove('d-none');
    titleEl.textContent = `${skillName} — Question Bank`;
    listEl.innerHTML = '<div class="text-center py-3"><div class="spinner-border spinner-border-sm text-primary"></div> Loading questions...</div>';

    try {
        const res = await apiFetch(`/api/admin/skills/${skillId}/questions`);
        const data = await res.json();
        if (!res.ok) {
            listEl.innerHTML = `<div class="alert alert-danger">${escapeHtml(data.error || 'Could not load questions.')}</div>`;
            return;
        }

        if (!data.questions || !data.questions.length) {
            listEl.innerHTML = '<div class="text-muted small py-3 text-center">No questions yet for this skill. Click "Add Question to Skill" to author MCQs.</div>';
            return;
        }

        window._adminQuestionsCache = {};
        data.questions.forEach(q => { window._adminQuestionsCache[q.id] = q; });

        listEl.innerHTML = data.questions.map((q, idx) => `
            <div class="p-3 bg-white border rounded-3 mb-2 small">
                <div class="d-flex justify-content-between align-items-start gap-2 mb-1">
                    <div>
                        <strong>#${idx + 1} ${escapeHtml(q.question_text)}</strong>
                        <span class="badge bg-light text-muted border ms-1">${escapeHtml(q.difficulty)}</span>
                        <span class="badge bg-primary-subtle text-primary ms-1">${escapeHtml(q.topic)}</span>
                        <span class="badge ${q.is_active ? 'bg-success' : 'bg-secondary'} ms-1">${q.is_active ? 'Active' : 'Inactive'}</span>
                    </div>
                    <div class="d-flex gap-1 flex-shrink-0">
                        <button class="btn btn-sm btn-light border py-0 px-2" onclick="openAdminQuestionModal(${skillId}, ${q.id})"><i class="bi bi-pencil"></i></button>
                        <button class="btn btn-sm btn-outline-secondary py-0 px-2" onclick="toggleAdminQuestion(${q.id})">${q.is_active ? 'Disable' : 'Enable'}</button>
                        <button class="btn btn-sm btn-outline-danger py-0 px-2" onclick="deleteAdminQuestion(${q.id})"><i class="bi bi-trash"></i></button>
                    </div>
                </div>
                <div class="row g-1 text-muted">
                    <div class="col-md-6"><strong>A:</strong> ${escapeHtml(q.option_a)} ${q.correct_answer === 'A' ? '<span class="badge bg-success ms-1">Correct</span>' : ''}</div>
                    <div class="col-md-6"><strong>B:</strong> ${escapeHtml(q.option_b)} ${q.correct_answer === 'B' ? '<span class="badge bg-success ms-1">Correct</span>' : ''}</div>
                    <div class="col-md-6"><strong>C:</strong> ${escapeHtml(q.option_c)} ${q.correct_answer === 'C' ? '<span class="badge bg-success ms-1">Correct</span>' : ''}</div>
                    <div class="col-md-6"><strong>D:</strong> ${escapeHtml(q.option_d)} ${q.correct_answer === 'D' ? '<span class="badge bg-success ms-1">Correct</span>' : ''}</div>
                </div>
            </div>
        `).join('');
    } catch (err) {
        listEl.innerHTML = '<div class="alert alert-danger">Network error loading questions.</div>';
    }
}

function openAdminQuestionModal(skillId = null, questionId = null) {
    const modalEl = document.getElementById('adminQuestionModal');
    if (!modalEl) return;
    const existing = questionId && window._adminQuestionsCache ? window._adminQuestionsCache[questionId] : null;

    document.getElementById('adminQuestionModalTitle').textContent = existing ? 'Edit MCQ Question' : 'Add MCQ Question';
    document.getElementById('adminQIdInput').value = existing ? existing.id : '';
    if (existing) {
        document.getElementById('adminQSkillInput').value = existing.skill_id;
    } else if (skillId) {
        document.getElementById('adminQSkillInput').value = skillId;
    }
    document.getElementById('adminQTopicInput').value = existing ? (existing.topic || 'General') : 'General';
    document.getElementById('adminQDiffInput').value = existing ? (existing.difficulty || 'Medium') : 'Medium';
    document.getElementById('adminQTextInput').value = existing ? existing.question_text : '';
    document.getElementById('adminQOptA').value = existing ? existing.option_a : '';
    document.getElementById('adminQOptB').value = existing ? existing.option_b : '';
    document.getElementById('adminQOptC').value = existing ? existing.option_c : '';
    document.getElementById('adminQOptD').value = existing ? existing.option_d : '';
    document.getElementById('adminQCorrect').value = existing ? existing.correct_answer : 'A';
    document.getElementById('adminQExpl').value = existing ? (existing.explanation || '') : '';

    bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

async function saveAdminQuestion() {
    const qId = document.getElementById('adminQIdInput').value;
    const payload = {
        skill_id: Number(document.getElementById('adminQSkillInput').value),
        topic: document.getElementById('adminQTopicInput').value.trim() || 'General',
        difficulty: document.getElementById('adminQDiffInput').value,
        question_text: document.getElementById('adminQTextInput').value.trim(),
        option_a: document.getElementById('adminQOptA').value.trim(),
        option_b: document.getElementById('adminQOptB').value.trim(),
        option_c: document.getElementById('adminQOptC').value.trim(),
        option_d: document.getElementById('adminQOptD').value.trim(),
        correct_answer: document.getElementById('adminQCorrect').value,
        explanation: document.getElementById('adminQExpl').value.trim()
    };

    const url = qId ? `/api/admin/questions/${qId}` : '/api/admin/questions';
    const method = qId ? 'PUT' : 'POST';

    try {
        const res = await apiFetch(url, {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error || 'Failed to save question.', 'error');
            return;
        }
        showToast(data.message || 'Question saved!', 'success');
        bootstrap.Modal.getInstance(document.getElementById('adminQuestionModal'))?.hide();
        if (currentAdminSkillId) {
            loadAdminSkillQuestions(currentAdminSkillId, currentAdminSkillName);
        } else {
            setTimeout(() => window.location.reload(), 700);
        }
    } catch (err) {
        showToast('Network error saving question.', 'error');
    }
}

async function toggleAdminQuestion(questionId) {
    try {
        const res = await apiFetch(`/api/admin/questions/${questionId}/toggle`, { method: 'POST' });
        if (res.ok && currentAdminSkillId) {
            showToast('Question status updated.', 'success');
            loadAdminSkillQuestions(currentAdminSkillId, currentAdminSkillName);
        }
    } catch (err) {
        showToast('Network error toggling question.', 'error');
    }
}

async function deleteAdminQuestion(questionId) {
    if (!confirm('Delete this MCQ question permanently?')) return;
    try {
        const res = await apiFetch(`/api/admin/questions/${questionId}`, { method: 'DELETE' });
        if (res.ok && currentAdminSkillId) {
            showToast('Question deleted.', 'success');
            loadAdminSkillQuestions(currentAdminSkillId, currentAdminSkillName);
        }
    } catch (err) {
        showToast('Network error deleting question.', 'error');
    }
}

// -------------------------------------------------------------
// BLOCKCHAIN CERTIFICATE VERIFICATION LOOKUP
// -------------------------------------------------------------
async function handleVerificationLookup(event) {
    if (event) event.preventDefault();
    const input = document.getElementById('verifyQueryInput');
    if (!input || !input.value.trim()) {
        showToast('Please enter a verification hash or ID (e.g. SG-...).', 'warning');
        return;
    }
    window.location.href = `/verification?query=${encodeURIComponent(input.value.trim())}`;
}

// Global Initialization & Delegated Safe Event Listeners (No inline tojson quoting issues)
document.addEventListener('DOMContentLoaded', () => {
    initTheme();

    // Stop technical assessment timer if modal is closed
    const techModal = document.getElementById('techAssessmentModal');
    if (techModal) {
        techModal.addEventListener('hidden.bs.modal', stopTechTimer);
    }

    // Delegated click handlers using HTML-safe data-* attributes
    document.addEventListener('click', (event) => {
        const startTechBtn = event.target.closest('.js-start-tech-assessment');
        if (startTechBtn && !startTechBtn.disabled) {
            event.preventDefault();
            const skillId = Number(startTechBtn.dataset.skillId);
            const skillName = startTechBtn.dataset.skillName || '';
            startTechnicalAssessment(Number.isFinite(skillId) && skillId > 0 ? skillId : skillName, skillName);
            return;
        }

        const adminLoadQBtn = event.target.closest('.js-admin-load-questions');
        if (adminLoadQBtn) {
            event.preventDefault();
            loadAdminSkillQuestions(Number(adminLoadQBtn.dataset.skillId), adminLoadQBtn.dataset.skillName || '');
            return;
        }

        const adminEditSkillBtn = event.target.closest('.js-admin-edit-skill');
        if (adminEditSkillBtn) {
            event.preventDefault();
            openAdminSkillModal({
                id: Number(adminEditSkillBtn.dataset.skillId),
                name: adminEditSkillBtn.dataset.skillName || '',
                category: adminEditSkillBtn.dataset.skillCategory || 'Programming',
                passing_score: Number(adminEditSkillBtn.dataset.skillPassing || 60),
                description: adminEditSkillBtn.dataset.skillDesc || ''
            });
            return;
        }

        const removeLearnEl = event.target.closest('.js-remove-learning-skill');
        if (removeLearnEl) {
            event.preventDefault();
            removeLearningSkill(removeLearnEl.dataset.skill || '');
            return;
        }

        const openSwapBtn = event.target.closest('.js-open-swap-modal');
        if (openSwapBtn) {
            event.preventDefault();
            const peerId = Number(openSwapBtn.dataset.peerId);
            const peerName = openSwapBtn.dataset.peerName || 'Peer';
            const peerSkills = (openSwapBtn.dataset.peerSkills || '').split('||').filter(Boolean);
            const mySkills = (openSwapBtn.dataset.mySkills || '').split('||').filter(Boolean);
            openSwapRequestModal(peerId, peerName, peerSkills, mySkills);
            return;
        }

        const swapSessionBtn = event.target.closest('.js-open-swap-session');
        if (swapSessionBtn) {
            event.preventDefault();
            openSwapSessionModal(Number(swapSessionBtn.dataset.swapId), swapSessionBtn.dataset.skillName || '');
            return;
        }

        const swapAssessBtn = event.target.closest('.js-start-swap-assessment');
        if (swapAssessBtn) {
            event.preventDefault();
            startSwapAssessment(Number(swapAssessBtn.dataset.swapId), swapAssessBtn.dataset.skillName || '');
        }
    });

    setTimeout(() => {
        document.querySelectorAll('.alert-auto-dismiss').forEach(el => {
            el.style.opacity = '0';
            setTimeout(() => el.remove(), 400);
        });
    }, 4000);
});
