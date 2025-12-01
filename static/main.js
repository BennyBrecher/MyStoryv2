const fileInput = document.getElementById('faceUpload');
const uploadZone = document.getElementById('uploadZone');
const previewContainer = document.getElementById('previewContainer');
const previewImage = document.getElementById('previewImage');
const storySelection = document.getElementById('storySelection');
const characterDetails = document.getElementById('characterDetails');
const generateSection = document.getElementById('generateSection');
const storyForm = document.getElementById('storyForm');

let currentSessionId = null;
let statusInterval = null;

// Handle file selection
fileInput.addEventListener('change', (e) => {
    const file = e.target.files[0];
    if (file) {
        const reader = new FileReader();
        reader.onload = (event) => {
            previewImage.src = event.target.result;
            previewContainer.classList.add('active');
            
            setTimeout(() => {
                storySelection.classList.add('active');
            }, 500);
        };
        reader.readAsDataURL(file);
    }
});

// Watch for story selection
document.querySelectorAll('input[name="story"]').forEach(radio => {
    radio.addEventListener('change', () => {
        setTimeout(() => {
            characterDetails.classList.add('active');
        }, 300);
    });
});

// Watch for name input and gender selection
const nameInput = document.getElementById('childName');
const genderRadios = document.querySelectorAll('input[name="gender"]');

function checkFormComplete() {
    if (nameInput.value.trim() !== '' && 
        document.querySelector('input[name="gender"]:checked')) {
        generateSection.classList.add('active');
    }
}

nameInput.addEventListener('input', checkFormComplete);
genderRadios.forEach(radio => {
    radio.addEventListener('change', checkFormComplete);
});

// Form submission - start parallel generation
storyForm.addEventListener('submit', (e) => {
    e.preventDefault();
    
    const formData = new FormData(storyForm);
    const btn = document.querySelector('.generate-btn');
    
    // Disable form
    btn.disabled = true;
    btn.innerHTML = '<span class="btn-text">Starting parallel generation... 🚀</span>';
    document.querySelector('.container').style.opacity = '0.8';
    document.querySelector('.container').style.pointerEvents = 'none';
    
    console.log('Starting generation...');
    
    fetch('/generate_story', {
        method: 'POST',
        body: formData
    })
    .then(response => {
        if (!response.ok) {
            return response.json().then(err => {
                throw new Error(err.error || 'Server error');
            });
        }
        return response.json();
    })
    .then(data => {
        if (!data.success) {
            throw new Error(data.error || 'Unknown error');
        }
        
        currentSessionId = data.session_id;
        console.log('Session started:', currentSessionId);
        
        // Show page grid and start polling
        showPageGrid();
        pollProgress(currentSessionId);
    })
    .catch(error => {
        console.error('Error:', error);
        alert('Error: ' + error.message);
        
        // Re-enable form
        btn.disabled = false;
        btn.innerHTML = '<span class="btn-sparkle">✨</span><span class="btn-text">Create My Story!</span><span class="btn-sparkle">✨</span>';
        document.querySelector('.container').style.opacity = '1';
        document.querySelector('.container').style.pointerEvents = 'auto';
    });
});

// Show grid of all pages
function showPageGrid() {
    // Hide form
    document.querySelector('.container').style.display = 'none';
    
    // Create page grid
    const gridHTML = `
        <div class="page-grid-container">
            <h2 class="grid-title">✨ Generating Your Book ✨</h2>
            <div class="progress-summary">
                <span id="progressText">Starting...</span>
                <span id="progressPercent">0%</span>
            </div>
            
            <div class="page-grid">
    <div class="page-item" id="page-cover">
        <div class="page-preview loading">
            <span class="loading-spinner">⏳</span>
        </div>
        <div class="page-label">Cover</div>
    </div>

    ${Array.from({length: 12}, (_, i) => i + 1).map(num => `
        <div class="page-item" id="page-${num}">
            <div class="page-preview loading">
                <span class="loading-spinner">⏳</span>
            </div>
            <div class="page-label">Page ${num}</div>
            <button class="retry-btn" style="display:none;" onclick="retryPage(${num})">
                🔄 Retry
            </button>
        </div>
    `).join('')}

    <div class="page-item" id="page-tribute">
        <div class="page-preview loading">
            <span class="loading-spinner">⏳</span>
        </div>
        <div class="page-label">Tribute</div>
        <button class="retry-btn" style="display:none;" onclick="retryPage('tribute')">
            🔄 Retry
        </button>
        </div>
    </div>
    
    <div class="action-buttons">
                <button id="finalizeBtn" class="finalize-btn" style="display:none;">
                    📚 Finalize Book
                </button>
                <button id="downloadBtn" class="download-btn" style="display:none;">
                    📥 Download PDF
                </button>
            </div>
        </div>

    `;
    
    document.body.insertAdjacentHTML('beforeend', gridHTML);
}

// Poll for generation progress
function pollProgress(sessionId) {
    if (statusInterval) {
        clearInterval(statusInterval);
    }
    statusInterval = setInterval(() => {
        fetch(`/status/${sessionId}`)
            .then(response => response.json())
            .then(data => {
                console.log('Status:', data);
                
                updatePageGrid(data);
                
                // Only stop polling on fatal error
                if (data.status === 'failed') {
                    clearInterval(statusInterval);
                    statusInterval = null;
                    alert('Generation failed: ' + data.error);
                }
            })
            .catch(error => {
                console.error('Status check error:', error);
            });
    }, 2000);
}

// Update the page grid with current status
function updatePageGrid(data) {
    const progress = data.progress;
    
    // Update progress text
    document.getElementById('progressText').textContent = 
        `${progress.completed}/${progress.total} pages complete`;
    document.getElementById('progressPercent').textContent = 
        `${progress.percent}%`;
    
    // Update cover
    const coverData = data.pages.cover;
    updatePageItem('cover', coverData);
    
    // Update each page
    Object.entries(data.pages.pages).forEach(([pageNum, pageData]) => {
        updatePageItem(pageNum, pageData);
    });
    // tribute
    if (data.pages.tribute) {
        updatePageItem('tribute', data.pages.tribute);
    }
    // Decide whether to show Finalize button
    const finalizeBtn = document.getElementById('finalizeBtn');
    if (finalizeBtn) {
        const allPagesSuccess = Object.values(data.pages.pages)
            .every(p => p.status === 'success');
        const coverOk = data.pages.cover.status === 'success';
        const tributeExists = !!data.pages.tribute;
        const tributeStatus = tributeExists ? data.pages.tribute.status : null;

        // Require tribute to be success if it exists
        const tributeOk = !tributeExists || tributeStatus === 'success';
        
        if (allPagesSuccess && coverOk && tributeOk) {
            finalizeBtn.style.display = 'block';
            finalizeBtn.disabled = false;
        } else {
            finalizeBtn.style.display = 'none';
        }
    }
}

// Update individual page item
function updatePageItem(pageId, pageData) {
    const pageElement = document.getElementById(`page-${pageId}`);
    if (!pageElement) return;

    const preview = pageElement.querySelector('.page-preview');
    const retryBtn = pageElement.querySelector('.retry-btn');

    const oldStatus = preview.dataset.status;
    const oldSrc    = preview.dataset.src || '';

    const newStatus = pageData.status;
    const newSrc    = pageData.image_url || '';
    const isSkipped = pageData.skipped === true;

    // If nothing actually changed, do nothing → no flicker
    if (oldStatus === newStatus && oldSrc === newSrc) {
        return;
    }

    preview.dataset.status = newStatus;
    preview.dataset.src = newSrc;

    // Remove all status classes
    preview.classList.remove('loading', 'success', 'failed', 'generating');

    switch (newStatus) {
        case 'pending':
        case 'generating':
            preview.classList.add('generating');
            preview.innerHTML = '<span class="loading-spinner">⏳</span>';
            if (retryBtn) retryBtn.style.display = 'none';
            break;

        case 'success':
            preview.classList.add('success');
            if (newSrc) {
                // 🔴 No more Date.now() cache busting
                preview.innerHTML = `<img src="${newSrc}" alt="Page ${pageId}">`;
            } else {
                preview.innerHTML = '<span class="success-icon">✓</span>';
            }
            if (retryBtn) retryBtn.style.display = isSkipped ? 'none' : 'block';
            break;

        case 'failed':
            preview.classList.add('failed');
            preview.innerHTML = `
                <span class="error-icon">✗</span>
                <div class="error-msg">${pageData.error || 'Failed'}</div>
            `;
            if (retryBtn) retryBtn.style.display = isSkipped ? 'none' : 'block';
            break;
    }
}



// Retry a specific page
window.retryPage = function(pageNum) {
    console.log('Retrying page', pageNum);
    
    const pageElement = document.getElementById(`page-${pageNum}`);
    const preview = pageElement.querySelector('.page-preview');
    const retryBtn = pageElement.querySelector('.retry-btn');
    
    // Show loading state
    preview.classList.remove('failed');
    preview.classList.add('generating');
    preview.innerHTML = '<span class="loading-spinner">⏳</span>';
    retryBtn.style.display = 'none';
    
    fetch(`/retry_page/${currentSessionId}/${pageNum}`, {
        method: 'POST'
    })
    .then(response => response.json())
    .then(data => {
        console.log('Retry started:', data);
        pollProgress(currentSessionId);
    })
    .catch(error => {
        console.error('Retry error:', error);
        alert('Failed to retry: ' + error.message);
    });
};

// Finalize book (create PDF)
document.addEventListener('click', (e) => {
    if (e.target.id === 'finalizeBtn') {
        const btn = e.target;
        btn.disabled = true;
        btn.textContent = 'Creating PDF...';
        
        fetch(`/finalize/${currentSessionId}`, {
            method: 'POST'
        })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                btn.style.display = 'none';
                document.getElementById('downloadBtn').style.display = 'block';
                if (statusInterval) {
                    clearInterval(statusInterval);
                    statusInterval = null;
                }
            } else {
                alert('Error: ' + data.error);
                btn.disabled = false;
                btn.textContent = '📚 Finalize Book';
            }
        })
        .catch(error => {
            alert('Error: ' + error.message);
            btn.disabled = false;
            btn.textContent = '📚 Finalize Book';
        });
    }
    
    if (e.target.id === 'downloadBtn') {
        window.location.href = `/download/${currentSessionId}`;
    }
});

// Drag and drop
uploadZone.addEventListener('dragover', (e) => {
    e.preventDefault();
    uploadZone.style.borderColor = '#ffd700';
    uploadZone.style.transform = 'rotate(0deg) scale(1.05)';
});

uploadZone.addEventListener('dragleave', () => {
    uploadZone.style.borderColor = '#ff6b9d';
    uploadZone.style.transform = 'rotate(-1deg)';
});

uploadZone.addEventListener('drop', (e) => {
    e.preventDefault();
    uploadZone.style.borderColor = '#ff6b9d';
    uploadZone.style.transform = 'rotate(-1deg)';
    
    const files = e.dataTransfer.files;
    if (files.length > 0) {
        fileInput.files = files;
        const event = new Event('change');
        fileInput.dispatchEvent(event);
    }
});