const API_URL = '/api';

if (typeof window === 'undefined' || typeof document === 'undefined') {
    console.log("script.js is browser-only. Start the app with 'node server.js' and open http://localhost:3000.");
} else {

const INITIAL_MEDIA_RENDER_LIMIT = 36;
const MEDIA_RENDER_BATCH_SIZE = 36;
const MAX_BACKGROUND_AUTOPLAY_VIDEOS = 6;
const VIDEO_PLAYBACK_MARGIN = 160;

const state = {
    folders: [],
    todos: [],
    searchQuery: '',
    todoSearchQuery: '',
    currentView: 'home', // 'home' or 'folder'
    panicMode: localStorage.getItem('panicMode') === 'true',
    currentFolderMedia: [],
    mediaFilter: 'all',
    mediaSort: 'priority',
    mediaRenderLimit: INITIAL_MEDIA_RENDER_LIMIT,
    lightboxIndex: -1,
    editingTodoId: null
};

const elements = {
    folderGrid: document.getElementById('folderGrid'),
    folderSearch: document.getElementById('folderSearch'),
    imageView: document.getElementById('imageView'),
    imageGrid: document.getElementById('imageGrid'),
    currentFolderTitle: document.getElementById('currentFolderTitle'),
    folderMediaCount: document.getElementById('folderMediaCount'),
    mediaTypeFilter: document.getElementById('mediaTypeFilter'),
    mediaSort: document.getElementById('mediaSort'),
    backBtn: document.getElementById('backBtn'),
    lightbox: document.getElementById('lightbox'),
    lightboxImg: document.getElementById('lightboxImg'),
    closeLightbox: document.getElementById('closeLightbox'),
    lightboxPrev: document.getElementById('lightboxPrev'),
    lightboxNext: document.getElementById('lightboxNext'),
    lightboxCounter: document.getElementById('lightboxCounter'),
    controls: document.querySelector('.controls'),
    todoSidebar: document.getElementById('todoSidebar'),
    todoList: document.getElementById('todoList'),
    todoInput: document.getElementById('todoInput'),
    todoDescInput: document.getElementById('todoDescInput'),
    todoSearch: document.getElementById('todoSearch'),
    shelfCount: document.getElementById('shelfCount'),
    addTodoBtn: document.getElementById('addTodoBtn'),
    avatarModal: document.getElementById('avatarModal'),
    avatarModalOverlay: document.getElementById('avatarModalOverlay'),
    avatarModalClose: document.getElementById('avatarModalClose'),
    avatarUrlInput: document.getElementById('avatarUrlInput'),
    avatarLoadBtn: document.getElementById('avatarLoadBtn'),
    avatarHint: document.getElementById('avatarHint'),
    avatarCropWrap: document.getElementById('avatarCropWrap'),
    avatarCropStage: document.getElementById('avatarCropStage'),
    avatarCropImg: document.getElementById('avatarCropImg'),
    avatarZoom: document.getElementById('avatarZoom'),
    avatarRemoveBtn: document.getElementById('avatarRemoveBtn'),
    avatarCancelBtn: document.getElementById('avatarCancelBtn'),
    avatarSaveBtn: document.getElementById('avatarSaveBtn'),
    toggleTodo: document.getElementById('toggleTodo'),
    panicBtn: document.getElementById('panicBtn')
};

let mediaAutoplayObserver = null;
let mediaAutoplayUpdateFrame = null;

async function init() {
    console.log("Initializing Gallery SPA...");
    applyPanicState();
    await fetchFolders();
    await fetchTodos();
    setupListeners();
}

async function fetchFolders() {
    try {
        const response = await fetch(`${API_URL}/folders`);
        state.folders = await response.json();
        console.log("Folders loaded:", state.folders.length);
        renderFolders();
    } catch (err) {
        console.error("Failed to fetch folders:", err);
        elements.folderGrid.innerHTML = `<div class="error">Failed to connect to the local gallery server. Check the gallery folder in the app settings.</div>`;
    }
}

function setupListeners() {
    if (elements.folderSearch) {
        elements.folderSearch.addEventListener('input', (e) => {
            state.searchQuery = e.target.value.toLowerCase();
            renderFolders();
        });
    }

    if (elements.backBtn) {
        elements.backBtn.addEventListener('click', showFolderList);
    }

    if (elements.closeLightbox) {
        elements.closeLightbox.addEventListener('click', (e) => {
            e.stopPropagation();
            closeLightbox();
        });
    }

    if (elements.lightboxPrev) {
        elements.lightboxPrev.addEventListener('click', (e) => {
            e.stopPropagation();
            navigateLightbox(-1);
        });
    }

    if (elements.lightboxNext) {
        elements.lightboxNext.addEventListener('click', (e) => {
            e.stopPropagation();
            navigateLightbox(1);
        });
    }

    // Close on overlay click
    elements.lightbox.addEventListener('click', (e) => {
        if (e.target.classList.contains('lightbox-overlay') || e.target.id === 'lightbox') {
            closeLightbox();
        }
    });

    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeLightbox();
            if (elements.avatarModal && !elements.avatarModal.classList.contains('hidden')) {
                closeAvatarModal();
            }
        }
        if (!elements.lightbox.classList.contains('hidden')) {
            if (e.key === 'ArrowLeft') navigateLightbox(-1);
            if (e.key === 'ArrowRight') navigateLightbox(1);
        }
    });

    if (elements.mediaTypeFilter) {
        elements.mediaTypeFilter.addEventListener('change', (e) => {
            state.mediaFilter = e.target.value;
            state.mediaRenderLimit = INITIAL_MEDIA_RENDER_LIMIT;
            renderMediaGrid();
        });
    }

    if (elements.mediaSort) {
        elements.mediaSort.addEventListener('change', (e) => {
            state.mediaSort = e.target.value;
            state.mediaRenderLimit = INITIAL_MEDIA_RENDER_LIMIT;
            renderMediaGrid();
        });
    }

    if (elements.panicBtn) {
        elements.panicBtn.addEventListener('click', togglePanicMode);
    }

    if (elements.toggleTodo) {
        elements.toggleTodo.addEventListener('click', () => {
            elements.todoSidebar.classList.toggle('active');
        });
    }

    if (elements.addTodoBtn) {
        elements.addTodoBtn.addEventListener('click', addTodo);
    }

    if (elements.todoInput) {
        elements.todoInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') addTodo();
        });
    }

    if (elements.todoDescInput) {
        elements.todoDescInput.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') addTodo();
        });
    }

    if (elements.todoSearch) {
        elements.todoSearch.addEventListener('input', (e) => {
            state.todoSearchQuery = e.target.value.toLowerCase();
            renderTodos();
        });
    }

    setupShelfDragAndDrop();
    setupAvatarEditor();

    document.addEventListener('visibilitychange', resumeVisibleMedia);
    window.addEventListener('scroll', scheduleMediaPlaybackUpdate, { passive: true });
    window.addEventListener('resize', scheduleMediaPlaybackUpdate);
}

function closeLightbox() {
    console.log("Closing lightbox...");
    elements.lightbox.classList.add('hidden');
    state.lightboxIndex = -1;

    // Stop any video playback
    const video = elements.lightbox.querySelector('video');
    if (video) {
        video.pause();
        video.src = '';
        video.load();
        video.remove(); // Remove dynamic video element
    }
    elements.lightboxImg.src = '';
    elements.lightboxImg.classList.add('hidden');
    scheduleMediaPlaybackUpdate();
}

function renderFolders() {
    if (state.currentView !== 'home') return;

    elements.folderGrid.innerHTML = '';

    const filtered = state.folders.filter(f => f.name.toLowerCase().includes(state.searchQuery));

    if (filtered.length === 0) {
        elements.folderGrid.innerHTML = `<div class="empty-state">No folders found in Galleries/</div>`;
        return;
    }

    filtered.forEach(folder => {
        const card = document.createElement('div');
        card.className = 'folder-card';

        const previewUrl = folder.preview ? `${window.location.origin}${folder.preview}` : 'https://placehold.co/600x400/161b22/FFFFFF?text=Empty+Gallery';

        let mediaHtml = `<img src="${previewUrl}" class="folder-preview" alt="${folder.name}" loading="lazy" decoding="async">`;
        if (folder.isPreviewVideo) {
            mediaHtml = `<video src="${previewUrl}" class="folder-preview" muted loop playsinline preload="metadata" disablepictureinpicture></video>`;
        }

        card.innerHTML = `
            ${mediaHtml}
            <div class="folder-menu-btn" title="Folder Options">
                <i class="fas fa-ellipsis-v"></i>
            </div>
            <div class="folder-dropdown">
                <div class="folder-dropdown-item add-more-files">
                    <i class="fas fa-plus"></i> Add More
                </div>
                <div class="folder-dropdown-item rename-folder">
                    <i class="fas fa-edit"></i> Rename
                </div>
                <div class="folder-dropdown-item delete-folder danger">
                    <i class="fas fa-trash"></i> Delete
                </div>
            </div>
            <div class="folder-overlay">
                <h3>${folder.name}</h3>
                <div class="folder-meta">
                    <span class="item-count">${folder.count}</span>
                    <span>Items</span>
                </div>
            </div>
        `;

        const menuBtn = card.querySelector('.folder-menu-btn');
        const dropdown = card.querySelector('.folder-dropdown');
        const addMoreOption = card.querySelector('.add-more-files');

        const renameOption = card.querySelector('.rename-folder');
        const deleteOption = card.querySelector('.delete-folder');

        menuBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            // Close all other dropdowns first
            document.querySelectorAll('.folder-dropdown').forEach(d => {
                if (d !== dropdown) d.classList.remove('active');
            });
            dropdown.classList.toggle('active');
        });

        addMoreOption.addEventListener('click', (e) => {
            e.stopPropagation();
            dropdown.classList.remove('active');
            initiateAddMore(folder.name);
        });

        renameOption.addEventListener('click', (e) => {
            e.stopPropagation();
            dropdown.classList.remove('active');
            renameFolder(folder.name);
        });

        deleteOption.addEventListener('click', (e) => {
            e.stopPropagation();
            dropdown.classList.remove('active');
            deleteFolder(folder.name);
        });

        // Close menu on click outside
        document.addEventListener('click', () => {
            dropdown.classList.remove('active');
        });

        card.addEventListener('click', () => openFolder(folder.name));
        elements.folderGrid.appendChild(card);

        const previewVideo = card.querySelector('video.folder-preview');
        if (previewVideo) {
            configureVideoElement(previewVideo, { preload: 'metadata', autoplay: false });
            observeAutoplayVideo(previewVideo);
        }
    });
    scheduleMediaPlaybackUpdate();
}

function initiateAddMore(folderName) {
    console.log("Opening Add More modal for:", folderName);
    const modal = document.getElementById('addMoreModal');
    const placeholder = document.getElementById('targetFolderNamePlaceholder');
    const dropZone = document.getElementById('modalDropZone');
    const fileInput = document.getElementById('modalFileInput');
    const progressContainer = document.getElementById('modalProgressContainer');
    const closeBtn = document.getElementById('closeModalBtn');
    const overlay = document.getElementById('closeModal');

    placeholder.textContent = folderName;
    modal.classList.remove('hidden');
    progressContainer.classList.add('hidden');

    const closeModal = () => {
        modal.classList.add('hidden');
        // Clean up listeners by cloning nodes (removes all attached listeners)
        const newDropZone = dropZone.cloneNode(true);
        dropZone.parentNode.replaceChild(newDropZone, dropZone);
        const newFileInput = fileInput.cloneNode(true);
        fileInput.parentNode.replaceChild(newFileInput, fileInput);
        closeBtn.onclick = null;
        overlay.onclick = null;
    };

    closeBtn.onclick = closeModal;
    overlay.onclick = closeModal;

    // Get the fresh nodes after cleanup
    const freshDropZone = document.getElementById('modalDropZone');
    const freshFileInput = document.getElementById('modalFileInput');

    freshDropZone.addEventListener('click', () => freshFileInput.click());

    ['dragenter', 'dragover'].forEach(name => {
        freshDropZone.addEventListener(name, (e) => {
            e.preventDefault();
            freshDropZone.classList.add('drag-active');
        });
    });

    ['dragleave', 'drop'].forEach(name => {
        freshDropZone.addEventListener(name, (e) => {
            e.preventDefault();
            freshDropZone.classList.remove('drag-active');
        });
    });

    freshDropZone.addEventListener('drop', (e) => {
        const files = Array.from(e.dataTransfer.files);
        handleModalFiles(folderName, files);
    });

    freshFileInput.addEventListener('change', (e) => {
        handleModalFiles(folderName, Array.from(e.target.files));
    });
}

function handleModalFiles(folderName, files) {
    const media = files.filter(f => {
        const type = f.type.toLowerCase();
        const name = f.name.toLowerCase();
        return type.startsWith('image/') ||
            type.startsWith('video/') ||
            name.endsWith('.webm') ||
            name.endsWith('.gif') ||
            name.endsWith('.mp4');
    });

    if (media.length === 0) return;
    uploadToFolder(folderName, media);
}

async function uploadToFolder(folderName, media) {
    const progressContainer = document.getElementById('modalProgressContainer');
    const progressFill = document.getElementById('modalProgressFill');
    const progressText = document.getElementById('modalProgressText');
    const toast = document.getElementById('uploadStatus');

    progressContainer.classList.remove('hidden');
    progressFill.style.width = '0%';
    progressText.textContent = `Adding ${media.length} items to ${folderName}...`;

    const formData = new FormData();
    formData.append('folderName', folderName);
    media.forEach(file => formData.append('images', file));

    try {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', `${API_URL}/upload`, true);

        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable) {
                const percent = (e.loaded / e.total) * 100;
                progressFill.style.width = `${percent}%`;
            }
        };

        xhr.onload = async () => {
            if (xhr.status === 200) {
                let result = {};
                try {
                    result = JSON.parse(xhr.responseText);
                } catch (err) {
                    result = {};
                }
                const removed = result.removedTodoCount || 0;
                progressText.textContent = removed > 0
                    ? `Success! Removed ${removed} shelf item${removed === 1 ? '' : 's'}.`
                    : "Success! Refreshing...";
                toast.classList.remove('hidden'); // Show small success toast at bottom

                setTimeout(async () => {
                    document.getElementById('addMoreModal').classList.add('hidden');
                    toast.classList.add('hidden');
                    await fetchFolders();
                    await fetchTodos();
                    if (state.currentView === 'folder' && elements.currentFolderTitle.textContent === folderName) {
                        await openFolder(folderName);
                    }
                }, 1000);
            } else {
                alert("Upload failed: " + xhr.responseText);
            }
        };

        xhr.send(formData);
    } catch (err) {
        console.error("Upload error:", err);
        alert("Upload failed.");
    }
}

async function renameFolder(oldName) {
    const newName = prompt(`Rename Folder "${oldName}" to:`, oldName);
    if (!newName || newName === oldName) return;

    try {
        const response = await fetch(`${API_URL}/folders/rename`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ oldName, newName })
        });

        if (response.ok) {
            await fetchFolders();
        } else {
            alert(await response.text());
        }
    } catch (err) {
        console.error("Rename failed:", err);
    }
}

async function deleteFolder(name) {
    if (!confirm(`Are you SURE you want to delete the folder "${name}"? This will delete all images inside it forever.`)) return;

    try {
        const response = await fetch(`${API_URL}/folders/${encodeURIComponent(name)}`, {
            method: 'DELETE'
        });

        if (response.ok) {
            await fetchFolders();
        } else {
            alert(await response.text());
        }
    } catch (err) {
        console.error("Deletion failed:", err);
    }
}

async function deleteMedia(folderName, src) {
    if (!confirm("Remove this item from disk?")) return;

    try {
        const response = await fetch(`${API_URL}/media`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ src })
        });

        if (response.ok) {
            await openFolder(folderName); // Refresh view
            await fetchFolders(); // Update previews/counts
        }
    } catch (err) {
        console.error("Media delete failed:", err);
    }
}

async function openFolder(name) {
    console.log("Opening folder:", name);
    try {
        const response = await fetch(`${API_URL}/folders/${encodeURIComponent(name)}`);
        const data = await response.json();

        state.currentView = 'folder';
        elements.currentFolderTitle.textContent = name;
        state.currentFolderMedia = data.images;
        state.mediaRenderLimit = INITIAL_MEDIA_RENDER_LIMIT;
        renderMediaGrid();

        // Toggle View UI
        elements.controls.classList.add('hidden');
        elements.folderGrid.classList.add('hidden');
        elements.imageView.classList.remove('hidden');
        window.scrollTo(0, 0);
        scheduleMediaPlaybackUpdate();

    } catch (err) {
        console.error("Error opening folder:", err);
    }
}

function getMediaKind(src) {
    const lower = src.toLowerCase();
    if (lower.endsWith('.gif')) return 'gif';
    if (lower.endsWith('.webp')) return 'webp';
    if (lower.endsWith('.webm') || lower.endsWith('.mp4')) return 'video';
    return 'image';
}

function getMediaTimestamp(src) {
    const fileName = src.split('/').pop() || '';
    const match = fileName.match(/^(\d+)/);
    return match ? Number(match[1]) : 0;
}

function isAnimatedImage(src) {
    return /\.(gif|webp)(?:$|\?)/i.test(src);
}

function configureVideoElement(video, options = {}) {
    const preload = options.preload || 'metadata';
    const autoplay = options.autoplay === true;

    video.muted = true;
    video.defaultMuted = true;
    video.volume = 0;
    video.loop = true;
    video.autoplay = autoplay;
    video.playsInline = true;
    video.preload = preload;
    video.disablePictureInPicture = true;
    video.dataset.shouldPlay = autoplay ? 'true' : 'false';
    video.setAttribute('muted', '');
    video.setAttribute('loop', '');
    video.setAttribute('playsinline', '');
    video.setAttribute('preload', preload);

    if (autoplay) {
        video.setAttribute('autoplay', '');
    } else {
        video.removeAttribute('autoplay');
    }
}

function canPlayManagedVideo(video) {
    if (!video || state.panicMode || document.hidden || !video.isConnected) return false;
    if (video.classList.contains('lightbox-video')) {
        return !elements.lightbox.classList.contains('hidden');
    }
    return video.dataset.shouldPlay === 'true';
}

function ensureVideoPlayback(video) {
    if (!canPlayManagedVideo(video)) return;

    const playPromise = video.play();
    if (playPromise && typeof playPromise.catch === 'function') {
        playPromise.catch(() => {
            if (canPlayManagedVideo(video)) {
                video.addEventListener('canplay', () => ensureVideoPlayback(video), { once: true });
            }
        });
    }
}

function createAutoplayVideo(src, className = '', keepAlive = true) {
    const video = document.createElement('video');
    video.src = src;
    video.className = className;
    configureVideoElement(video, {
        preload: keepAlive ? 'metadata' : 'auto',
        autoplay: !keepAlive
    });

    video.addEventListener('loadeddata', () => ensureVideoPlayback(video));
    video.addEventListener('canplay', () => ensureVideoPlayback(video));
    video.addEventListener('stalled', () => setTimeout(() => ensureVideoPlayback(video), 250));
    if (keepAlive) {
        video.addEventListener('pause', () => {
            if (video.dataset.shouldPlay === 'true') {
                requestAnimationFrame(() => ensureVideoPlayback(video));
            }
        });
    }

    return video;
}

function getMediaAutoplayObserver() {
    if (!('IntersectionObserver' in window)) return null;

    if (!mediaAutoplayObserver) {
        mediaAutoplayObserver = new IntersectionObserver((entries) => {
            entries.forEach((entry) => {
                const video = entry.target;
                video.dataset.inViewport = entry.isIntersecting ? 'true' : 'false';

                if (!entry.isIntersecting) {
                    video.dataset.shouldPlay = 'false';
                    video.pause();
                }
            });
            scheduleMediaPlaybackUpdate();
        }, {
            rootMargin: `${VIDEO_PLAYBACK_MARGIN}px 0px`,
            threshold: 0.1
        });
    }

    return mediaAutoplayObserver;
}

function observeAutoplayVideo(video) {
    const observer = getMediaAutoplayObserver();
    if (observer) {
        observer.observe(video);
    } else {
        video.dataset.inViewport = 'true';
        video.dataset.shouldPlay = 'true';
        ensureVideoPlayback(video);
    }
}

function resetMediaAutoplayObserver() {
    if (mediaAutoplayObserver) {
        mediaAutoplayObserver.disconnect();
        mediaAutoplayObserver = null;
    }
    mediaAutoplayUpdateFrame = null;
}

function isInPlaybackRange(element) {
    const rect = element.getBoundingClientRect();
    return rect.bottom >= -VIDEO_PLAYBACK_MARGIN && rect.top <= window.innerHeight + VIDEO_PLAYBACK_MARGIN;
}

function getBackgroundAutoplayVideos() {
    return Array.from(document.querySelectorAll('.image-item video, .folder-card video'));
}

function pauseManagedVideo(video) {
    video.dataset.shouldPlay = 'false';
    if (!video.paused) video.pause();
}

function pauseBackgroundVideos() {
    getBackgroundAutoplayVideos().forEach(pauseManagedVideo);
}

function scheduleMediaPlaybackUpdate() {
    if (mediaAutoplayUpdateFrame || typeof requestAnimationFrame !== 'function') return;
    mediaAutoplayUpdateFrame = requestAnimationFrame(() => {
        mediaAutoplayUpdateFrame = null;
        syncManagedVideoPlayback();
    });
}

function syncManagedVideoPlayback() {
    const videos = getBackgroundAutoplayVideos();
    const lightboxOpen = elements.lightbox && !elements.lightbox.classList.contains('hidden');

    if (document.hidden || state.panicMode || lightboxOpen) {
        videos.forEach(pauseManagedVideo);
        return;
    }

    const viewportCenter = window.innerHeight / 2;
    const selected = new Set(
        videos
            .filter(video => video.dataset.inViewport === 'true' && isInPlaybackRange(video))
            .map(video => {
                const rect = video.getBoundingClientRect();
                return {
                    video,
                    distance: Math.abs((rect.top + rect.height / 2) - viewportCenter)
                };
            })
            .sort((a, b) => a.distance - b.distance)
            .slice(0, MAX_BACKGROUND_AUTOPLAY_VIDEOS)
            .map(item => item.video)
    );

    videos.forEach((video) => {
        if (selected.has(video)) {
            video.dataset.shouldPlay = 'true';
            ensureVideoPlayback(video);
        } else {
            pauseManagedVideo(video);
        }
    });
}

function resumeVisibleMedia() {
    if (document.hidden || state.panicMode) {
        document.querySelectorAll('video').forEach(video => video.pause());
        return;
    }

    const lightboxVideo = elements.lightbox.querySelector('.lightbox-video');
    if (lightboxVideo) ensureVideoPlayback(lightboxVideo);
    scheduleMediaPlaybackUpdate();
}

function getVisibleMedia() {
    const priority = { video: 0, gif: 1, webp: 1, image: 2 };
    const filtered = state.currentFolderMedia.filter(src => {
        const kind = getMediaKind(src);
        if (state.mediaFilter === 'all') return true;
        if (state.mediaFilter === 'gif') return kind === 'gif' || kind === 'webp';
        if (state.mediaFilter === 'image') return kind === 'image' || kind === 'gif' || kind === 'webp';
        return kind === state.mediaFilter;
    });

    return filtered.sort((a, b) => {
        const aKind = getMediaKind(a);
        const bKind = getMediaKind(b);
        if (state.mediaSort === 'name-asc') return a.localeCompare(b);
        if (state.mediaSort === 'name-desc') return b.localeCompare(a);
        if (state.mediaSort === 'newest') return getMediaTimestamp(b) - getMediaTimestamp(a);
        if (state.mediaSort === 'oldest') return getMediaTimestamp(a) - getMediaTimestamp(b);
        if (priority[aKind] !== priority[bKind]) return priority[aKind] - priority[bKind];
        return a.localeCompare(b);
    });
}

function renderMediaGrid() {
    resetMediaAutoplayObserver();
    elements.imageGrid.innerHTML = '';
    const visibleMedia = getVisibleMedia();
    const total = state.currentFolderMedia.length;

    if (elements.folderMediaCount) {
        elements.folderMediaCount.textContent = `${visibleMedia.length} / ${total} items`;
    }

    if (visibleMedia.length === 0) {
        elements.imageGrid.innerHTML = `<div class="empty-state">No media matches this filter.</div>`;
        scheduleMediaPlaybackUpdate();
        return;
    }

    visibleMedia.slice(0, state.mediaRenderLimit).forEach((src, index) => {
        const item = document.createElement('div');
        item.className = 'image-item';

        const delBtn = document.createElement('button');
        delBtn.className = 'delete-media-btn';
        delBtn.innerHTML = '<i class="fas fa-trash"></i>';
        delBtn.onclick = (e) => {
            e.stopPropagation();
            deleteMedia(elements.currentFolderTitle.textContent, src);
        };
        item.appendChild(delBtn);

        const fullUrl = `${window.location.origin}${src}`;
        const kind = getMediaKind(src);
        const isVideo = kind === 'video';

        if (isVideo) {
            const video = createAutoplayVideo(fullUrl);
            item.appendChild(video);
            observeAutoplayVideo(video);
        } else {
            const img = document.createElement('img');
            img.src = fullUrl;
            img.decoding = 'async';
            img.loading = isAnimatedImage(src) ? 'eager' : 'lazy';
            if (isAnimatedImage(src)) {
                img.fetchPriority = 'high';
            }
            item.appendChild(img);
        }

        item.addEventListener('click', () => {
            openLightboxByIndex(index);
        });

        elements.imageGrid.appendChild(item);
    });

    if (visibleMedia.length > state.mediaRenderLimit) {
        const loadMore = document.createElement('button');
        loadMore.className = 'load-more-media';
        loadMore.textContent = `Load more (${visibleMedia.length - state.mediaRenderLimit})`;
        loadMore.addEventListener('click', () => {
            state.mediaRenderLimit += MEDIA_RENDER_BATCH_SIZE;
            renderMediaGrid();
        });
        elements.imageGrid.appendChild(loadMore);
    }

    scheduleMediaPlaybackUpdate();
}

function openLightboxByIndex(index) {
    const visibleMedia = getVisibleMedia();
    if (visibleMedia.length === 0) return;
    const safeIndex = (index + visibleMedia.length) % visibleMedia.length;
    const src = visibleMedia[safeIndex];
    openLightbox(`${window.location.origin}${src}`, getMediaKind(src) === 'video', safeIndex);
}

function openLightbox(src, isVideo, index = 0) {
    const container = elements.lightbox;
    const img = elements.lightboxImg;
    const visibleMedia = getVisibleMedia();
    state.lightboxIndex = index;
    pauseBackgroundVideos();

    // Reset previous
    img.classList.add('hidden');
    img.removeAttribute('src');
    const oldVideo = container.querySelector('.lightbox-video');
    if (oldVideo) oldVideo.remove();

    if (isVideo) {
        const video = createAutoplayVideo(src, 'lightbox-video', false);
        video.controls = true;
        container.appendChild(video);
    } else {
        requestAnimationFrame(() => {
            img.src = src;
        });
        img.classList.remove('hidden');
    }

    if (elements.lightboxCounter) {
        elements.lightboxCounter.textContent = `${index + 1} / ${visibleMedia.length}`;
    }

    container.classList.remove('hidden');
    const activeVideo = container.querySelector('.lightbox-video');
    if (activeVideo) ensureVideoPlayback(activeVideo);
}

function navigateLightbox(direction) {
    if (state.lightboxIndex < 0) return;
    openLightboxByIndex(state.lightboxIndex + direction);
}

function showFolderList() {
    state.currentView = 'home';
    elements.imageView.classList.add('hidden');
    elements.controls.classList.remove('hidden');
    elements.folderGrid.classList.remove('hidden');
    renderFolders();
}

async function fetchTodos() {
    try {
        const response = await fetch(`${API_URL}/todos`);
        state.todos = await response.json();
        renderTodos();
    } catch (err) {
        console.error("Failed to fetch todos:", err);
    }
}

// ---- Shelf display helpers ----
const AVATAR_COLORS = [
    '#5b6470', '#6d6cf6', '#4f7bd6', '#3f9e8a', '#b5793f',
    '#a85a8c', '#6f6bbd', '#4d8f5a', '#c0684f', '#9a7bc4'
];

function hashString(str) {
    let h = 0;
    for (let i = 0; i < str.length; i++) {
        h = (h * 31 + str.charCodeAt(i)) | 0;
    }
    return Math.abs(h);
}

function normalizeHref(text) {
    return text.startsWith('http') ? text : `https://${text}`;
}

// pornpics /pornstars/<slug>/  ->  https://cdni.pornpics.com/models/<first>/<name>.jpg
// The CDN uses underscores between name parts (kenzie-kai -> kenzie_kai.jpg);
// hyphen form is kept as a fallback candidate.
function getModelImageCandidates(rawUrl) {
    try {
        const url = new URL(normalizeHref(rawUrl));
        const host = url.hostname.replace(/^www\./, '');
        if (!/(^|\.)pornpics\.com$/i.test(host)) return [];
        const m = url.pathname.match(/\/pornstars\/([^\/?#]+)\/?$/i);
        if (!m) return [];
        const slug = decodeURIComponent(m[1]).toLowerCase();
        const first = slug[0];
        if (!first) return [];
        const base = `https://cdni.pornpics.com/models/${first}/`;
        const underscore = slug.replace(/-/g, '_');
        const candidates = [base + underscore + '.jpg'];
        if (slug !== underscore) candidates.push(base + slug + '.jpg');
        return candidates;
    } catch (e) {
        return [];
    }
}

function getShelfDisplay(todo) {
    const raw = (todo.text || '').trim();
    const isLink = raw.startsWith('http') || raw.includes('www.');
    let domain = '';

    if (isLink) {
        try {
            const url = new URL(normalizeHref(raw));
            domain = url.hostname.replace(/^www\./, '');
            const q = url.searchParams.get('q');
            if (q) domain += ` · ${q}`;
        } catch (e) {
            domain = raw.replace(/^https?:\/\/(www\.)?/, '').split('/')[0];
        }
    }

    // Prefer the saved name; fall back to a readable piece of the URL, then the raw text.
    let name = (todo.description || '').trim();
    if (!name && isLink) {
        try {
            const url = new URL(normalizeHref(raw));
            const seg = url.pathname.split('/').filter(Boolean).pop();
            name = seg ? decodeURIComponent(seg).replace(/[-_]/g, ' ') : url.hostname.replace(/^www\./, '');
        } catch (e) { name = raw; }
    }
    if (!name) name = raw;

    const words = name.split(/\s+/).filter(Boolean);
    const initials = words.length >= 2
        ? (words[0][0] + words[1][0])
        : name.slice(0, 2);

    const color = AVATAR_COLORS[hashString(name || raw) % AVATAR_COLORS.length];
    // Custom avatar wins; otherwise derive from the link
    const images = todo.avatar ? [todo.avatar] : (isLink ? getModelImageCandidates(raw) : []);

    return { isLink, name, domain, initials, color, images, href: isLink ? normalizeHref(raw) : '' };
}

function renderTodos() {
    if (!elements.todoList) return;
    elements.todoList.innerHTML = '';

    const filteredTodos = state.todos.filter(todo => {
        const haystack = `${todo.text || ''} ${todo.description || ''}`.toLowerCase();
        return haystack.includes(state.todoSearchQuery);
    });

    if (elements.shelfCount) {
        elements.shelfCount.textContent = state.todos.length;
    }

    if (filteredTodos.length === 0) {
        const empty = document.createElement('li');
        empty.className = 'todo-empty-state';
        empty.textContent = state.todoSearchQuery ? 'No matching links.' : 'Your shelf is empty.';
        elements.todoList.appendChild(empty);
        return;
    }

    filteredTodos.forEach((todo) => {
        const index = state.todos.indexOf(todo);

        // Inline editor state for this item
        if (state.editingTodoId === todo.id) {
            elements.todoList.appendChild(buildTodoEditor(todo));
            return;
        }

        const d = getShelfDisplay(todo);

        const li = document.createElement('li');
        li.className = 'todo-item';
        li.draggable = true;
        li.dataset.index = index;
        li.title = todo.text || '';

        // Drag handle
        const handle = document.createElement('span');
        handle.className = 'drag-handle';
        handle.innerHTML = `<svg width="12" height="16" viewBox="0 0 24 24" fill="currentColor">
            <circle cx="9" cy="5" r="1.6"/><circle cx="9" cy="12" r="1.6"/><circle cx="9" cy="19" r="1.6"/>
            <circle cx="15" cy="5" r="1.6"/><circle cx="15" cy="12" r="1.6"/><circle cx="15" cy="19" r="1.6"/>
        </svg>`;
        li.appendChild(handle);

        // Avatar (initials by default; model thumbnail overlaid when available)
        const avatar = document.createElement('span');
        avatar.className = 'shelf-avatar';
        avatar.style.background = d.color;
        avatar.textContent = d.initials;
        if (d.images && d.images.length) {
            const img = document.createElement('img');
            img.alt = '';
            img.loading = 'lazy';
            img.decoding = 'async';
            img.draggable = false;
            img.referrerPolicy = 'no-referrer';
            let candidate = 0;
            img.onerror = () => {
                candidate += 1;
                if (candidate < d.images.length) {
                    img.src = d.images[candidate];
                } else {
                    img.remove(); // all candidates failed -> initials show
                }
            };
            img.src = d.images[0];
            avatar.appendChild(img);
        }

        // Pen overlay -> avatar editor modal
        const pen = document.createElement('button');
        pen.className = 'avatar-edit';
        pen.title = todo.avatar ? 'Change avatar' : 'Set custom avatar';
        pen.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>
        </svg>`;
        pen.addEventListener('click', (e) => {
            e.stopPropagation();
            openAvatarModal(todo);
        });
        avatar.appendChild(pen);
        li.appendChild(avatar);

        // Body: name + domain
        const body = document.createElement('div');
        body.className = 'shelf-body';

        const nameEl = document.createElement('div');
        nameEl.className = 'shelf-name';
        nameEl.textContent = d.name;
        body.appendChild(nameEl);

        if (d.domain) {
            const domainEl = document.createElement('a');
            domainEl.className = 'shelf-domain';
            domainEl.href = d.href;
            domainEl.target = '_blank';
            domainEl.rel = 'noreferrer';
            domainEl.draggable = false;
            domainEl.textContent = d.domain;
            body.appendChild(domainEl);
        }
        li.appendChild(body);

        // Open in new tab
        if (d.isLink) {
            const open = document.createElement('a');
            open.className = 'shelf-open';
            open.href = d.href;
            open.target = '_blank';
            open.rel = 'noreferrer';
            open.draggable = false;
            open.title = 'Open link';
            open.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>
            </svg>`;
            li.appendChild(open);
        }

        // Edit
        const edit = document.createElement('button');
        edit.className = 'edit-todo';
        edit.title = 'Edit link & title';
        edit.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>
        </svg>`;
        edit.addEventListener('click', (e) => {
            e.stopPropagation();
            state.editingTodoId = todo.id;
            renderTodos();
        });
        li.appendChild(edit);

        // Delete
        const del = document.createElement('button');
        del.className = 'delete-todo';
        del.title = 'Remove from shelf';
        del.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M18 6L6 18M6 6l12 12"/>
        </svg>`;
        del.addEventListener('click', (e) => {
            e.stopPropagation();
            deleteTodo(todo.id);
        });
        li.appendChild(del);

        // Drag events (drop targeting is handled at the list level)
        li.addEventListener('dragstart', handleDragStart);
        li.addEventListener('dragend', handleDragEnd);

        elements.todoList.appendChild(li);
    });
}

function buildTodoEditor(todo) {
    const li = document.createElement('li');
    li.className = 'todo-item todo-item-editing';

    const form = document.createElement('div');
    form.className = 'shelf-edit';

    const nameInput = document.createElement('input');
    nameInput.className = 'shelf-edit-name';
    nameInput.placeholder = 'Title / name';
    nameInput.value = todo.description || '';

    const linkInput = document.createElement('input');
    linkInput.className = 'shelf-edit-link';
    linkInput.placeholder = 'Link';
    linkInput.value = todo.text || '';

    const actions = document.createElement('div');
    actions.className = 'shelf-edit-actions';

    const saveBtn = document.createElement('button');
    saveBtn.className = 'shelf-save';
    saveBtn.textContent = 'Save';

    const cancelBtn = document.createElement('button');
    cancelBtn.className = 'shelf-cancel';
    cancelBtn.textContent = 'Cancel';

    const commit = () => {
        const text = linkInput.value.trim();
        const description = nameInput.value.trim();
        if (!text) {
            linkInput.focus();
            return;
        }
        updateTodo(todo.id, { text, description });
    };
    const cancel = () => {
        state.editingTodoId = null;
        renderTodos();
    };

    saveBtn.addEventListener('click', commit);
    cancelBtn.addEventListener('click', cancel);
    [nameInput, linkInput].forEach(inp => {
        inp.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { e.preventDefault(); commit(); }
            if (e.key === 'Escape') { e.preventDefault(); cancel(); }
        });
    });

    actions.appendChild(saveBtn);
    actions.appendChild(cancelBtn);
    form.appendChild(nameInput);
    form.appendChild(linkInput);
    form.appendChild(actions);
    li.appendChild(form);

    // Focus the title once it's in the DOM
    requestAnimationFrame(() => nameInput.focus());
    return li;
}

async function updateTodo(id, fields) {
    try {
        const response = await fetch(`${API_URL}/todos/${id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(fields)
        });
        if (!response.ok) {
            alert(await response.text());
            return;
        }
        const updated = await response.json();
        const idx = state.todos.findIndex(t => t.id === id);
        if (idx > -1) state.todos[idx] = { ...state.todos[idx], ...updated };
        state.editingTodoId = null;
        renderTodos();
    } catch (err) {
        console.error("Failed to update todo:", err);
    }
}

/* ---- Avatar editor (paste / URL -> pan & zoom crop -> data URL) ---- */
const AVATAR_STAGE = 280;   // crop viewport size (px), matches CSS
const AVATAR_EXPORT = 256;  // saved avatar resolution

const avatarEditor = {
    todoId: null,
    hasImage: false,
    natW: 0, natH: 0,
    scale: 1, minScale: 1, maxScale: 1,
    ox: 0, oy: 0
};

function setupAvatarEditor() {
    if (!elements.avatarModal) return;

    elements.avatarModalClose.addEventListener('click', closeAvatarModal);
    elements.avatarModalOverlay.addEventListener('click', closeAvatarModal);
    elements.avatarCancelBtn.addEventListener('click', closeAvatarModal);

    elements.avatarLoadBtn.addEventListener('click', () => {
        loadAvatarFromUrl(elements.avatarUrlInput.value.trim());
    });
    elements.avatarUrlInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            loadAvatarFromUrl(elements.avatarUrlInput.value.trim());
        }
    });

    // Ctrl+V anywhere while the modal is open
    document.addEventListener('paste', (e) => {
        if (elements.avatarModal.classList.contains('hidden')) return;
        const items = e.clipboardData?.items || [];
        for (const item of items) {
            if (item.type.startsWith('image/')) {
                e.preventDefault();
                const file = item.getAsFile();
                const reader = new FileReader();
                reader.onload = () => avatarSetImage(reader.result);
                reader.readAsDataURL(file);
                return;
            }
        }
        // No image on the clipboard -> try pasted text as a URL
        const text = e.clipboardData?.getData('text/plain')?.trim();
        if (text && /^https?:\/\//i.test(text) && document.activeElement !== elements.avatarUrlInput) {
            e.preventDefault();
            elements.avatarUrlInput.value = text;
            loadAvatarFromUrl(text);
        }
    });

    // Pan
    let panning = false, startX = 0, startY = 0, startOx = 0, startOy = 0;
    elements.avatarCropStage.addEventListener('pointerdown', (e) => {
        if (!avatarEditor.hasImage) return;
        panning = true;
        startX = e.clientX; startY = e.clientY;
        startOx = avatarEditor.ox; startOy = avatarEditor.oy;
        elements.avatarCropStage.setPointerCapture(e.pointerId);
    });
    elements.avatarCropStage.addEventListener('pointermove', (e) => {
        if (!panning) return;
        avatarEditor.ox = startOx + (e.clientX - startX);
        avatarEditor.oy = startOy + (e.clientY - startY);
        clampAvatarOffsets();
        applyAvatarTransform();
    });
    elements.avatarCropStage.addEventListener('pointerup', (e) => {
        panning = false;
        elements.avatarCropStage.releasePointerCapture(e.pointerId);
    });

    // Zoom: slider + wheel (anchored to viewport center)
    elements.avatarZoom.addEventListener('input', () => {
        const t = Number(elements.avatarZoom.value) / 100;
        setAvatarScale(avatarEditor.minScale + t * (avatarEditor.maxScale - avatarEditor.minScale));
    });
    elements.avatarCropStage.addEventListener('wheel', (e) => {
        if (!avatarEditor.hasImage) return;
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.08 : 1 / 1.08;
        setAvatarScale(avatarEditor.scale * factor);
        syncAvatarZoomSlider();
    }, { passive: false });

    elements.avatarSaveBtn.addEventListener('click', saveAvatarCrop);
    elements.avatarRemoveBtn.addEventListener('click', () => {
        const id = avatarEditor.todoId;
        closeAvatarModal();
        updateTodo(id, { avatar: '' });
    });
}

function openAvatarModal(todo) {
    avatarEditor.todoId = todo.id;
    avatarEditor.hasImage = false;
    elements.avatarUrlInput.value = '';
    elements.avatarHint.innerHTML = 'Or copy an image anywhere and press <b>Ctrl+V</b> while this window is open.';
    elements.avatarCropWrap.classList.add('hidden');
    elements.avatarSaveBtn.disabled = true;
    elements.avatarRemoveBtn.classList.toggle('hidden', !todo.avatar);
    elements.avatarModal.classList.remove('hidden');
    elements.avatarUrlInput.focus();
}

function closeAvatarModal() {
    elements.avatarModal.classList.add('hidden');
    elements.avatarCropImg.removeAttribute('src');
    avatarEditor.todoId = null;
    avatarEditor.hasImage = false;
}

async function loadAvatarFromUrl(url) {
    if (!url) return;
    if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
    elements.avatarHint.textContent = 'Loading image...';
    try {
        // Same-origin proxy fetch keeps the canvas untainted for cross-origin images
        const response = await fetch(`${API_URL}/proxy?url=${encodeURIComponent(url)}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        if (!blob.type.startsWith('image/')) throw new Error('Not an image');
        const reader = new FileReader();
        reader.onload = () => avatarSetImage(reader.result);
        reader.readAsDataURL(blob);
    } catch (err) {
        console.error('Avatar URL load failed:', err);
        elements.avatarHint.textContent = 'Could not load that URL as an image. Try another link or paste the image itself (Ctrl+V).';
    }
}

function avatarSetImage(dataUrl) {
    const img = elements.avatarCropImg;
    img.onload = () => {
        avatarEditor.natW = img.naturalWidth;
        avatarEditor.natH = img.naturalHeight;
        // Cover the stage entirely
        avatarEditor.minScale = Math.max(AVATAR_STAGE / avatarEditor.natW, AVATAR_STAGE / avatarEditor.natH);
        avatarEditor.maxScale = avatarEditor.minScale * 5;
        avatarEditor.scale = avatarEditor.minScale;
        // Center
        avatarEditor.ox = (AVATAR_STAGE - avatarEditor.natW * avatarEditor.scale) / 2;
        avatarEditor.oy = (AVATAR_STAGE - avatarEditor.natH * avatarEditor.scale) / 2;
        avatarEditor.hasImage = true;

        elements.avatarZoom.value = 0;
        elements.avatarCropWrap.classList.remove('hidden');
        elements.avatarSaveBtn.disabled = false;
        elements.avatarHint.textContent = 'Image loaded. Position and zoom, then hit Save.';
        applyAvatarTransform();
    };
    img.src = dataUrl;
}

function setAvatarScale(next) {
    const s0 = avatarEditor.scale;
    const s1 = Math.max(avatarEditor.minScale, Math.min(avatarEditor.maxScale, next));
    if (s1 === s0) return;
    // Keep the image point under the viewport center fixed while zooming
    const cx = (AVATAR_STAGE / 2 - avatarEditor.ox) / s0;
    const cy = (AVATAR_STAGE / 2 - avatarEditor.oy) / s0;
    avatarEditor.scale = s1;
    avatarEditor.ox = AVATAR_STAGE / 2 - cx * s1;
    avatarEditor.oy = AVATAR_STAGE / 2 - cy * s1;
    clampAvatarOffsets();
    applyAvatarTransform();
}

function syncAvatarZoomSlider() {
    const range = avatarEditor.maxScale - avatarEditor.minScale;
    const t = range > 0 ? (avatarEditor.scale - avatarEditor.minScale) / range : 0;
    elements.avatarZoom.value = Math.round(t * 100);
}

function clampAvatarOffsets() {
    const w = avatarEditor.natW * avatarEditor.scale;
    const h = avatarEditor.natH * avatarEditor.scale;
    avatarEditor.ox = Math.min(0, Math.max(AVATAR_STAGE - w, avatarEditor.ox));
    avatarEditor.oy = Math.min(0, Math.max(AVATAR_STAGE - h, avatarEditor.oy));
}

function applyAvatarTransform() {
    elements.avatarCropImg.style.transform =
        `translate(${avatarEditor.ox}px, ${avatarEditor.oy}px) scale(${avatarEditor.scale})`;
}

function saveAvatarCrop() {
    if (!avatarEditor.hasImage || avatarEditor.todoId === null) return;

    const canvas = document.createElement('canvas');
    canvas.width = AVATAR_EXPORT;
    canvas.height = AVATAR_EXPORT;
    const ctx = canvas.getContext('2d');

    const s = avatarEditor.scale;
    // Visible source rect in image coordinates
    const sx = -avatarEditor.ox / s;
    const sy = -avatarEditor.oy / s;
    const sw = AVATAR_STAGE / s;
    ctx.drawImage(elements.avatarCropImg, sx, sy, sw, sw, 0, 0, AVATAR_EXPORT, AVATAR_EXPORT);

    const dataUrl = canvas.toDataURL('image/jpeg', 0.85);
    const id = avatarEditor.todoId;
    closeAvatarModal();
    updateTodo(id, { avatar: dataUrl });
}

/* ---- Shelf drag & drop (pointer-position based) ----
   One set of handlers on the list itself; the insertion point is
   computed from the pointer's Y position, so gaps between rows,
   child elements, and empty space below the list all behave. */
let draggedTodoId = null;

function setupShelfDragAndDrop() {
    const list = elements.todoList;
    if (!list) return;

    list.addEventListener('dragover', (e) => {
        if (draggedTodoId === null) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        positionDropIndicator(e.clientY);
    });

    list.addEventListener('drop', (e) => {
        if (draggedTodoId === null) return;
        e.preventDefault();
        commitShelfDrop(getRowAfterPointer(e.clientY));
    });

    list.addEventListener('dragleave', (e) => {
        // Only clear when truly leaving the list, not when crossing children
        if (!list.contains(e.relatedTarget)) removeDropIndicator();
    });
}

function getShelfRows() {
    return Array.from(elements.todoList.querySelectorAll('.todo-item:not(.dragging)'));
}

// First row whose vertical midpoint is below the pointer -> insert before it.
// Null means "insert at the end".
function getRowAfterPointer(y) {
    return getShelfRows().find(row => {
        const rect = row.getBoundingClientRect();
        return y < rect.top + rect.height / 2;
    }) || null;
}

function positionDropIndicator(y) {
    let indicator = elements.todoList.querySelector('.drop-indicator');
    if (!indicator) {
        indicator = document.createElement('li');
        indicator.className = 'drop-indicator';
    }
    const before = getRowAfterPointer(y);
    if (before) {
        elements.todoList.insertBefore(indicator, before);
    } else {
        elements.todoList.appendChild(indicator);
    }
}

function removeDropIndicator() {
    const indicator = elements.todoList?.querySelector('.drop-indicator');
    if (indicator) indicator.remove();
}

function commitShelfDrop(beforeRow) {
    removeDropIndicator();
    const from = state.todos.findIndex(t => t.id === draggedTodoId);
    draggedTodoId = null;
    if (from === -1) return;

    let to;
    if (beforeRow) {
        to = parseInt(beforeRow.dataset.index);
    } else {
        const rows = getShelfRows();
        const last = rows[rows.length - 1];
        to = last ? parseInt(last.dataset.index) + 1 : state.todos.length;
    }
    if (Number.isNaN(to)) return;
    moveTodo(from, to);
}

// Move item `from` -> insert it directly before the item currently at `to`.
function moveTodo(from, to) {
    const items = [...state.todos];
    if (from < 0 || from >= items.length) return;
    const [moved] = items.splice(from, 1);
    // Removing an earlier item shifts every later index down by one.
    const insertAt = from < to ? to - 1 : to;
    items.splice(Math.max(0, Math.min(insertAt, items.length)), 0, moved);

    state.todos = items;
    persistRanks();
    renderTodos();
    saveOrder();
}

// Bake the visual order into rank so a reload (which sorts by rank) keeps it.
function persistRanks() {
    const n = state.todos.length;
    state.todos.forEach((t, i) => { t.rank = n - i; });
}

function handleDragStart(e) {
    const idx = parseInt(this.dataset.index);
    draggedTodoId = state.todos[idx] ? state.todos[idx].id : null;
    this.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    // Firefox requires data to be set for the drag to start at all
    try { e.dataTransfer.setData('text/plain', String(draggedTodoId)); } catch (err) { }
}

function handleDragEnd() {
    this.classList.remove('dragging');
    removeDropIndicator();
    draggedTodoId = null;
}

async function saveOrder() {
    try {
        await fetch(`${API_URL}/todos/reorder`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ todos: state.todos })
        });
    } catch (err) {
        console.error("Failed to save order:", err);
    }
}

async function addTodo() {
    const text = elements.todoInput.value.trim();
    const description = elements.todoDescInput.value.trim();

    if (!text) return;

    try {
        const response = await fetch(`${API_URL}/todos`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text, description, rank: 0 })
        });
        const newTodo = await response.json();
        state.todos.push(newTodo);

        // Reset inputs
        elements.todoInput.value = '';
        elements.todoDescInput.value = '';

        renderTodos();
    } catch (err) {
        console.error("Failed to add todo:", err);
    }
}

async function deleteTodo(id) {
    try {
        await fetch(`${API_URL}/todos/${id}`, { method: 'DELETE' });
        state.todos = state.todos.filter(t => t.id !== id);
        renderTodos();
    } catch (err) {
        console.error("Failed to delete todo:", err);
    }
}

function togglePanicMode() {
    state.panicMode = !state.panicMode;
    localStorage.setItem('panicMode', state.panicMode);
    applyPanicState();
}

function applyPanicState() {
    if (state.panicMode) {
        document.body.classList.add('panic-enabled');
        document.querySelectorAll('video').forEach(video => video.pause());
        if (elements.panicBtn) {
            elements.panicBtn.classList.add('active');
            elements.panicBtn.innerHTML = '<i class="fas fa-shield-alt"></i> Safe View';
        }
    } else {
        document.body.classList.remove('panic-enabled');
        if (elements.panicBtn) {
            elements.panicBtn.classList.remove('active');
            elements.panicBtn.innerHTML = '<i class="fas fa-ghost"></i> Panic';
        }
        resumeVisibleMedia();
    }
}

document.addEventListener('DOMContentLoaded', init);

}
