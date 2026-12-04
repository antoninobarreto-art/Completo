// RioAiki Application Interactive Javascript

document.addEventListener('DOMContentLoaded', () => {
    initCsrfProtection();
    initThemeToggle();
    initFilters();
    initModals();
    initNotificationsBell();
});

function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
}

function injectCsrfInputIntoForm(form) {
    if (!form || (form.method || '').toUpperCase() !== 'POST') return;
    const token = getCsrfToken();
    if (!token) return;
    let input = form.querySelector('input[name="csrf_token"]');
    if (!input) {
        input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'csrf_token';
        form.appendChild(input);
    }
    input.value = token;
}

function initCsrfProtection() {
    document.querySelectorAll('form').forEach(injectCsrfInputIntoForm);
    document.addEventListener('submit', (e) => {
        if (e.target && e.target.tagName === 'FORM') {
            injectCsrfInputIntoForm(e.target);
        }
    }, true);

    if (window.fetch && !window.__dojochoCsrfFetchPatched) {
        const origFetch = window.fetch.bind(window);
        window.fetch = function (resource, init = {}) {
            const method = (init.method || (resource instanceof Request ? resource.method : 'GET')).toUpperCase();
            if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
                const urlStr = typeof resource === 'string' ? resource : (resource && resource.url ? resource.url : '');
                const isSameOrigin = !urlStr || urlStr.startsWith('/') || urlStr.startsWith(window.location.origin);
                if (isSameOrigin) {
                    const token = getCsrfToken();
                    if (token) {
                        const headers = new Headers(init.headers || (resource instanceof Request ? resource.headers : undefined));
                        if (!headers.has('X-CSRF-Token')) {
                            headers.set('X-CSRF-Token', token);
                        }
                        init = Object.assign({}, init, { headers });
                    }
                }
            }
            return origFetch(resource, init);
        };
        window.__dojochoCsrfFetchPatched = true;
    }
}

// Theme Toggle Functionality (Claro / Escuro com persistência localStorage para Desktop e Mobile)
function initThemeToggle() {
    const toggleBtns = document.querySelectorAll('#theme-toggle, #mobile-theme-toggle, #mobile-header-theme-toggle');
    const icons = document.querySelectorAll('#theme-icon, #mobile-theme-icon, #mobile-header-theme-icon');
    
    // Read saved theme or default to dark
    const savedTheme = localStorage.getItem('rioaiki_theme') || 'dark';
    const applyTheme = (isLight) => {
        if (isLight) {
            document.body.classList.add('light-theme');
        } else {
            document.body.classList.remove('light-theme');
        }
        icons.forEach(icon => {
            icon.className = isLight ? 'fa-solid fa-sun' : 'fa-solid fa-moon';
        });
        if (typeof window.updateChartThemeColors === 'function') {
            window.updateChartThemeColors();
        }
    };

    applyTheme(savedTheme === 'light');

    toggleBtns.forEach(btn => {
        btn.addEventListener('click', (e) => {
            e.preventDefault();
            const isLight = !document.body.classList.contains('light-theme');
            localStorage.setItem('rioaiki_theme', isLight ? 'light' : 'dark');
            applyTheme(isLight);
        });
    });
}

// Generic Modal Handling
function initModals() {
    document.querySelectorAll('[data-modal]').forEach(trigger => {
        trigger.addEventListener('click', (e) => {
            e.preventDefault();
            const modalId = trigger.getAttribute('data-modal');
            const modal = document.getElementById(modalId);
            if (modal) modal.classList.add('active');
        });
    });

    document.querySelectorAll('.modal-close, .modal-backdrop').forEach(closeBtn => {
        closeBtn.addEventListener('click', (e) => {
            if (e.target === closeBtn) {
                closeBtn.closest('.modal-backdrop').classList.remove('active');
            }
        });
    });
}

// Filters logic for pages
function initFilters() {
    const searchInput = document.getElementById('search-filter');
    const dojoFilter = document.getElementById('dojo-filter');
    const roleFilter = document.getElementById('role-filter');
    const statusFilter = document.getElementById('status-filter');
    const categoryFilter = document.getElementById('category-filter');

    const filterableCards = document.querySelectorAll('.filterable-item');

    function applyFilters() {
        const query = searchInput ? searchInput.value.toLowerCase() : '';
        const dojoVal = dojoFilter ? dojoFilter.value : 'all';
        const roleVal = roleFilter ? roleFilter.value : 'all';
        const statusVal = statusFilter ? statusFilter.value : 'all';
        const categoryVal = categoryFilter ? categoryFilter.value : 'all';

        filterableCards.forEach(card => {
            const text = card.textContent.toLowerCase();
            const cardDojo = card.getAttribute('data-dojo') || 'all';
            const cardRole = card.getAttribute('data-role') || 'all';
            const cardStatus = card.getAttribute('data-status') || 'all';
            const cardCategory = card.getAttribute('data-category') || 'all';

            const matchQuery = !query || text.includes(query);
            const matchDojo = dojoVal === 'all' || cardDojo === dojoVal;
            const matchRole = roleVal === 'all' || cardRole === roleVal;
            const matchStatus = statusVal === 'all' || cardStatus === statusVal;
            const matchCategory = categoryVal === 'all' || cardCategory === categoryVal;

            if (matchQuery && matchDojo && matchRole && matchStatus && matchCategory) {
                card.style.display = '';
            } else {
                card.style.display = 'none';
            }
        });
    }

    [searchInput, dojoFilter, roleFilter, statusFilter, categoryFilter].forEach(el => {
        if (el) el.addEventListener('input', applyFilters);
        if (el) el.addEventListener('change', applyFilters);
    });
}

// API Action: Approve Guest Request
async function approveGuestRequest(approvalId, status) {
    try {
        const response = await fetch(`/api/guest-approvals/${approvalId}/status?status=${status}`, {
            method: 'POST'
        });
        if (response.ok) {
            window.location.reload();
        } else {
            dojochoAlert('Erro ao atualizar aprovação de aluno convidado.');
        }
    } catch (err) {
        console.error(err);
        dojochoAlert('Erro na requisição.');
    }
}

// API Action: Approve Classified
async function approveClassified(classifiedId, status) {
    try {
        const formData = new FormData();
        formData.append('status', status);
        const response = await fetch(`/api/classifieds/${classifiedId}/status`, {
            method: 'POST',
            body: formData
        });
        if (response.ok) {
            window.location.reload();
        } else {
            const errData = await response.json().catch(() => ({}));
            dojochoAlert(errData.error || 'Erro ao atualizar anúncio.');
        }
    } catch (err) {
        console.error(err);
        dojochoAlert('Erro na requisição.');
    }
}

// API Action: Toggle Student Active Status
async function toggleUserStatus(userId, currentStatus) {
    if (currentStatus) {
        const ok = await dojochoConfirm('Inativar este aluno?', { variant: 'danger', confirmText: 'Inativar' });
        if (!ok) return;
    }
    try {
        const newStatus = !currentStatus;
        const response = await fetch(`/api/users/${userId}/toggle-status?is_active=${newStatus}`, {
            method: 'POST'
        });
        if (response.ok) {
            window.location.reload();
        } else {
            dojochoAlert('Erro ao alterar status do usuário.');
        }
    } catch (err) {
        console.error(err);
        dojochoAlert('Erro de rede.');
    }
}

// Client-Side File Size Validation (Boas Práticas de Mercado)
function validateFileSize(inputElement, maxMB) {
    if (inputElement.files && inputElement.files[0]) {
        const file = inputElement.files[0];
        const maxBytes = maxMB * 1024 * 1024;
        if (file.size > maxBytes) {
            dojochoAlert(`⚠️ Arquivo muito grande!\nO arquivo "${file.name}" tem ${(file.size / (1024 * 1024)).toFixed(2)} MB, que excede o limite máximo permitido de ${maxMB} MB.\n\nPor favor, escolha um arquivo menor.`);
            inputElement.value = ''; // Limpa a seleção
        }
    }
}

// Toggle Inline Single Class Guest Student Input
function toggleSingleClassGuestInput() {
    const panel = document.getElementById('single-class-guest-panel');
    const input = document.getElementById('single-guest-name-input');
    if (panel) {
        if (panel.style.display === 'none' || !panel.style.display) {
            panel.style.display = 'block';
            if (input) input.focus();
        } else {
            panel.style.display = 'none';
        }
    }
}

// Photo Insertion Method Switcher (Upload, URL, Paste, Webcam)
function switchPhotoMethod(selectElement) {
    const parent = selectElement.closest('.form-group') || selectElement.parentElement;
    const selected = selectElement.value;

    parent.querySelectorAll('.photo-method-panel').forEach(panel => {
        panel.style.display = 'none';
    });

    const activePanel = parent.querySelector(`.panel-${selected}`);
    if (activePanel) {
        activePanel.style.display = 'block';
    }
}

// Handle Clipboard Paste (Cut & Paste / Copiar e Colar Imagem)
function handleImagePaste(event, dropzone) {
    const items = (event.clipboardData || event.originalEvent.clipboardData).items;
    for (let index in items) {
        const item = items[index];
        if (item.kind === 'file' && item.type.startsWith('image/')) {
            const blob = item.getAsFile();
            const reader = new FileReader();
            reader.onload = function(e) {
                const base64Data = e.target.result;
                const hiddenInput = dropzone.querySelector('.paste-base64-input');
                const previewDiv = dropzone.querySelector('.paste-preview');
                if (hiddenInput) hiddenInput.value = base64Data;
                if (previewDiv) {
                    previewDiv.innerHTML = `<div style="display: flex; align-items: center; gap: 0.5rem; color: var(--accent-emerald); font-size: 0.8rem; font-weight: 700;">
                        <i class="fa-solid fa-circle-check"></i> Imagem Colada da Área de Transferência!
                    </div><img src="${base64Data}" style="max-height: 90px; border-radius: 8px; margin-top: 0.4rem; border: 2px solid var(--accent-emerald);">`;
                    previewDiv.style.display = 'block';
                }
            };
            reader.readAsDataURL(blob);
            event.preventDefault();
            break;
        }
    }
}

// Webcam Capture Helper
let activeStream = null;
async function startWebcam(btn) {
    const container = btn.closest('.photo-method-panel').querySelector('.webcam-container');
    const video = container.querySelector('.webcam-video');
    try {
        activeStream = await navigator.mediaDevices.getUserMedia({ video: true });
        video.srcObject = activeStream;
        container.style.display = 'block';
        btn.style.display = 'none';
    } catch (err) {
        dojochoAlert("⚠️ Não foi possível acessar a câmera. Verifique se o navegador possui permissão de uso da webcam.");
    }
}

function captureWebcam(btn) {
    const panel = btn.closest('.photo-method-panel');
    const video = panel.querySelector('.webcam-video');
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth || 640;
    canvas.height = video.videoHeight || 480;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    const base64Data = canvas.toDataURL('image/jpeg');

    const form = btn.closest('form');
    let hiddenInput = form.querySelector('input[name="photo_base64"]');
    if (!hiddenInput) {
        hiddenInput = document.createElement('input');
        hiddenInput.type = 'hidden';
        hiddenInput.name = 'photo_base64';
        form.appendChild(hiddenInput);
    }
    hiddenInput.value = base64Data;

    if (activeStream) {
        activeStream.getTracks().forEach(track => track.stop());
    }

    panel.querySelector('.webcam-container').style.display = 'none';
    panel.innerHTML = `<div style="display: flex; align-items: center; gap: 0.5rem; color: var(--accent-emerald); font-weight: 700; padding: 0.5rem; background: rgba(16, 185, 129, 0.1); border-radius: 6px;">
        <i class="fa-solid fa-camera"></i> Foto Capturada com Sucesso da Câmera!
    </div><img src="${base64Data}" style="max-height: 90px; border-radius: 8px; margin-top: 0.4rem; border: 2px solid var(--accent-emerald);">`;
}

// Dynamic Grid Column Selector (1, 2, 3, 4, 5 columns)
function changeGridColumns(gridId, selectElement) {
    if (typeof window.applyResponsiveGridColumns === 'function') {
        window.applyResponsiveGridColumns(gridId, selectElement);
        return;
    }
    const grid = document.getElementById(gridId);
    if (!grid || !selectElement) return;
    const count = Math.min(5, Math.max(1, parseInt(selectElement.value, 10) || 3));
    grid.className = grid.className.replace(/\bgrid-cols-\d\b/g, '').replace(/\bcols-5\b/g, '').trim();
    grid.classList.add(`grid-cols-${count}`);
    if (count === 5) grid.classList.add('cols-5');
    grid.style.display = 'grid';
    grid.style.width = '100%';
    grid.style.maxWidth = '100%';
    grid.style.boxSizing = 'border-box';
    grid.style.gridTemplateColumns = (count === 1) ? 'minmax(0, 1fr)' : `repeat(${count}, minmax(0, 1fr))`;
}

// Tab Switching for Management (Dojos, Senseis, Alunos)
function switchManagementTab(tabName) {
    document.querySelectorAll('.tab-pane').forEach(pane => {
        pane.style.display = 'none';
    });
    document.querySelectorAll('.subnav-tab').forEach(tab => {
        tab.classList.remove('active');
    });
    
    const activePane = document.getElementById(`tab-pane-${tabName}`);
    if (activePane) activePane.style.display = 'block';
    
    const activeTabBtn = document.getElementById(`tab-btn-${tabName}`);
    if (activeTabBtn) activeTabBtn.classList.add('active');

    if (typeof syncAllManagementGrids === 'function') {
        syncAllManagementGrids();
    }
}


// Password Visibility Toggle
function togglePasswordVisibility(inputId, iconId) {
    const input = document.getElementById(inputId);
    const icon = document.getElementById(iconId);
    if (input && icon) {
        if (input.type === 'password') {
            input.type = 'text';
            icon.classList.remove('fa-eye');
            icon.classList.add('fa-eye-slash');
            icon.style.color = 'var(--accent-cyan)';
        } else {
            input.type = 'password';
            icon.classList.remove('fa-eye-slash');
            icon.classList.add('fa-eye');
            icon.style.color = 'var(--text-dim)';
        }
    }
}

// Notifications Bell & Dropdown (Sprint 3 - v2.7.0)
function initNotificationsBell() {
    const desktopBtn = document.getElementById('notif-bell-btn');
    const mobileBtn = document.getElementById('mobile-notif-bell-btn');
    const dropdown = document.getElementById('notif-dropdown');
    const listEl = document.getElementById('notif-dropdown-list');
    const markAllBtn = document.getElementById('notif-mark-all-btn');
    const badges = [
        document.getElementById('notif-bell-badge'),
        document.getElementById('mobile-notif-bell-badge')
    ].filter(Boolean);

    if (!dropdown || !listEl || (!desktopBtn && !mobileBtn)) return;

    const categoryMeta = {
        EVENT_NEW: { icon: 'fa-solid fa-bullhorn', color: '#06B6D4', bg: 'rgba(6, 182, 212, 0.16)' },
        EVENT_RSVP: { icon: 'fa-solid fa-calendar-check', color: '#F59E0B', bg: 'rgba(245, 158, 11, 0.18)' },
        EVENT_UPCOMING: { icon: 'fa-solid fa-calendar-day', color: '#10B981', bg: 'rgba(16, 185, 129, 0.16)' },
        EXTRA_CLASS: { icon: 'fa-solid fa-star', color: '#F59E0B', bg: 'rgba(245, 158, 11, 0.18)' },
        PENDING_DIARY: { icon: 'fa-solid fa-clipboard-list', color: '#F59E0B', bg: 'rgba(245, 158, 11, 0.18)' },
        EXAM_READY: { icon: 'fa-solid fa-award', color: '#10B981', bg: 'rgba(16, 185, 129, 0.18)' }
    };

    function updateBadgeCount(unreadCount) {
        const count = Math.max(0, parseInt(unreadCount, 10) || 0);
        badges.forEach(badge => {
            badge.textContent = String(count);
            badge.style.display = count > 0 ? 'inline-block' : 'none';
        });
        if (markAllBtn) {
            markAllBtn.style.display = count > 0 ? 'inline-flex' : 'none';
        }
    }

    function renderNotifications(items) {
        listEl.replaceChildren();
        if (!Array.isArray(items) || items.length === 0) {
            const emptyDiv = document.createElement('div');
            emptyDiv.className = 'notif-empty';
            emptyDiv.textContent = 'Nenhum alerta pendente no momento.';
            listEl.appendChild(emptyDiv);
            return;
        }

        items.forEach(item => {
            const meta = categoryMeta[item.category] || {
                icon: 'fa-solid fa-bell',
                color: '#38BDF8',
                bg: 'rgba(56, 189, 248, 0.16)'
            };

            const anchor = document.createElement('a');
            anchor.href = item.link_url || '/';
            anchor.className = `notif-item ${item.is_read ? 'notif-item-read' : 'notif-item-unread'}`;

            const iconBox = document.createElement('div');
            iconBox.className = 'notif-item-icon';
            iconBox.style.background = meta.bg;
            iconBox.style.color = meta.color;
            const iconEl = document.createElement('i');
            iconEl.className = meta.icon;
            iconBox.appendChild(iconEl);

            const contentDiv = document.createElement('div');
            contentDiv.className = 'notif-item-content';

            const titleDiv = document.createElement('div');
            titleDiv.className = 'notif-item-title';
            if (item.category === 'EXTRA_CLASS') {
                const tagSpan = document.createElement('span');
                tagSpan.className = 'badge badge-amber';
                tagSpan.style.fontSize = '0.62rem';
                tagSpan.style.marginRight = '0.35rem';
                tagSpan.textContent = 'Aula Extraordinária';
                titleDiv.appendChild(tagSpan);
            }
            const titleText = document.createElement('span');
            titleText.textContent = item.title || 'Notificação';
            titleDiv.appendChild(titleText);

            const msgDiv = document.createElement('div');
            msgDiv.className = 'notif-item-msg';
            msgDiv.textContent = item.message || '';

            contentDiv.appendChild(titleDiv);
            contentDiv.appendChild(msgDiv);
            anchor.appendChild(iconBox);
            anchor.appendChild(contentDiv);

            anchor.addEventListener('click', () => {
                if (!item.is_read && item.notification_key) {
                    fetch('/api/notifications/mark-read', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ notification_key: item.notification_key }),
                        keepalive: true
                    }).catch(() => {});
                }
                closeDropdown();
            });

            listEl.appendChild(anchor);
        });
    }

    async function fetchNotifications() {
        try {
            const resp = await fetch('/api/notifications', { headers: { 'Accept': 'application/json' } });
            if (!resp.ok) return;
            const data = await resp.json();
            updateBadgeCount(data.unread_count);
            renderNotifications(data.items || data.notifications || []);
        } catch (err) {
            console.error('Erro ao carregar notificações:', err);
        }
    }

    function openDropdown() {
        dropdown.style.display = 'block';
        if (desktopBtn) {
            desktopBtn.classList.add('active');
            desktopBtn.setAttribute('aria-expanded', 'true');
        }
        fetchNotifications();
    }

    function closeDropdown() {
        dropdown.style.display = 'none';
        if (desktopBtn) {
            desktopBtn.classList.remove('active');
            desktopBtn.setAttribute('aria-expanded', 'false');
        }
    }

    function toggleDropdown(e) {
        e.preventDefault();
        e.stopPropagation();
        if (dropdown.style.display === 'block') {
            closeDropdown();
        } else {
            openDropdown();
        }
    }

    if (desktopBtn) desktopBtn.addEventListener('click', toggleDropdown);
    if (mobileBtn) mobileBtn.addEventListener('click', toggleDropdown);

    if (markAllBtn) {
        markAllBtn.addEventListener('click', async (e) => {
            e.preventDefault();
            e.stopPropagation();
            try {
                const resp = await fetch('/api/notifications/mark-read', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ mark_all: true })
                });
                if (!resp.ok) return;
                const data = await resp.json();
                updateBadgeCount(data.unread_count);
                renderNotifications(data.items || []);
            } catch (err) {
                console.error('Erro ao marcar notificações como lidas:', err);
            }
        });
    }

    document.addEventListener('click', (e) => {
        if (dropdown.style.display !== 'block') return;
        const clickedInside = dropdown.contains(e.target)
            || (desktopBtn && desktopBtn.contains(e.target))
            || (mobileBtn && mobileBtn.contains(e.target));
        if (!clickedInside) {
            closeDropdown();
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && dropdown.style.display === 'block') {
            closeDropdown();
        }
    });

    fetchNotifications();
}


