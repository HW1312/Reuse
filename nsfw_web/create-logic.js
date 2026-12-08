const API_URL = '/api';

const elements = {
    dropZone: document.getElementById('dropZone'),
    fileInput: document.getElementById('fileInput'),
    newFolderName: document.getElementById('newFolderName'),
    progressContainer: document.getElementById('progressContainer'),
    progressFill: document.getElementById('progressFill'),
    progressText: document.getElementById('progressText')
};

// Global event prevention
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());

function setupListeners() {
    elements.dropZone.addEventListener('click', () => {
        console.log("Drop zone clicked, opening file dialog...");
        elements.fileInput.click();
    });

    ['dragenter', 'dragover'].forEach(name => {
        elements.dropZone.addEventListener(name, (e) => {
            e.preventDefault();
            elements.dropZone.classList.add('drag-active');
        });
    });

    ['dragleave', 'drop'].forEach(name => {
        elements.dropZone.addEventListener(name, (e) => {
            e.preventDefault();
            elements.dropZone.classList.remove('drag-active');
        });
    });

    elements.dropZone.addEventListener('drop', handleDrop);
    elements.fileInput.addEventListener('change', (e) => {
        console.log("Files selected via input:", e.target.files.length);
        handleFiles(Array.from(e.target.files));
    });
}

async function handleDrop(e) {
    const files = Array.from(e.dataTransfer.files);
    console.log("Files dropped:", files.length);
    handleFiles(files);
}

async function handleFiles(files) {
    // Broaden filter: any image or common video formats
    const media = files.filter(f => {
        const type = f.type.toLowerCase();
        const name = f.name.toLowerCase();
        return type.startsWith('image/') ||
            type.startsWith('video/') ||
            name.endsWith('.webm') ||
            name.endsWith('.gif') ||
            name.endsWith('.mp4');
    });

    console.log(`Filtered media count: ${media.length} of ${files.length}`);

    if (media.length === 0) {
        alert("Please select supported media only (Images, GIFs, Videos)!");
        return;
    }

    let folderName = elements.newFolderName.value.trim();
    if (!folderName) {
        folderName = `New Gallery ${new Date().toLocaleDateString()}`;
    }

    uploadImages(folderName, media);
}

async function uploadImages(folderName, media) {
    console.log(`Starting upload to folder: ${folderName}, count: ${media.length}`);
    const formData = new FormData();
    formData.append('folderName', folderName);
    media.forEach(file => formData.append('images', file));

    // UI Feedback
    elements.progressContainer.classList.remove('hidden');
    elements.progressFill.style.width = '0%';
    elements.progressText.textContent = `Creating ${folderName} with ${media.length} items...`;

    try {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', `${API_URL}/upload`, true);

        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable) {
                const percent = (e.loaded / e.total) * 100;
                elements.progressFill.style.width = `${percent}%`;
            }
        };

        xhr.onload = () => {
            console.log("XHR finished with status:", xhr.status);
            if (xhr.status === 200) {
                let result = {};
                try {
                    result = JSON.parse(xhr.responseText);
                } catch (err) {
                    result = {};
                }
                const removed = result.removedTodoCount || 0;
                elements.progressText.textContent = removed > 0
                    ? `Done! Removed ${removed} shelf item${removed === 1 ? '' : 's'}. Redirecting...`
                    : "Done! Redirecting...";
                setTimeout(() => window.location.href = 'index.html', 1000);
            } else {
                alert("Upload failed: " + xhr.responseText);
            }
        };

        xhr.onerror = (err) => {
            console.error("XHR error:", err);
            alert("Network error during upload.");
        };

        xhr.send(formData);

    } catch (err) {
        console.error("Upload error catch:", err);
        alert("Gallery server not reachable. Check the gallery folder in the app settings.");
    }
}

async function showGalleryPath() {
    const hint = document.getElementById('galleryPathHint');
    if (!hint) return;
    try {
        const info = await (await fetch(`${API_URL}/info`)).json();
        if (info.galleryPath) {
            hint.textContent = `This will create a real folder in ${info.galleryPath}`;
        }
    } catch (err) {
        // Bleibt beim allgemeinen Text — kein Grund, die Seite zu stören.
    }
}

document.addEventListener('DOMContentLoaded', () => {
    console.log("Create logic ready.");
    setupListeners();
    showGalleryPath();
});
