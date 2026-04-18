document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("uploadForm");
  const fileInput = document.getElementById("fileInput");
  const selectedFile = document.getElementById("selectedFile");
  const progressContainer = document.getElementById("progress-container");
  const progressBar = document.getElementById("progress-bar");
  const progressText = document.getElementById("progress-text");
  const searchInput = document.getElementById("search");
  const refreshBtn = document.getElementById("refresh");
  const tbody = document.getElementById("files-tbody");
  const statusStorage = document.getElementById("status-storage");
  const statusExtra = document.getElementById("status-extra");

  let cachedFiles = [];

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    selectedFile.textContent = file ? `${file.name} selected` : "No file selected";
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = fileInput.files[0];
    if (!file) {
      showToast("Please choose a file first.", "error");
      return;
    }

    try {
      await uploadFile(file);
      fileInput.value = "";
      selectedFile.textContent = "No file selected";
      await loadFiles();
      await loadStatus();
    } catch (error) {
      showToast(error.message || "Upload failed.", "error");
    }
  });

  searchInput.addEventListener("input", debounce(() => renderTable(cachedFiles), 120));
  refreshBtn.addEventListener("click", async () => {
    await loadFiles();
    await loadStatus();
  });

  window.deleteFile = async (fileId) => {
    if (!confirm("Delete this file and all encrypted blocks?")) {
      return;
    }

    try {
      const response = await fetch(`/api/files/${fileId}`, { method: "DELETE" });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || "Delete failed.");
      }
      showToast("File deleted successfully.", "success");
      await loadFiles();
      await loadStatus();
    } catch (error) {
      showToast(error.message || "Could not delete the file.", "error");
    }
  };

  initialize();

  async function initialize() {
    await loadFiles();
    await loadStatus();
  }

  async function uploadFile(file) {
    progressContainer.classList.remove("hidden");
    setProgress(10);

    const formData = new FormData();
    formData.append("file", file);

    const xhr = new XMLHttpRequest();

    return new Promise((resolve, reject) => {
      xhr.open("POST", "/api/upload");

      xhr.upload.addEventListener("progress", (event) => {
        if (!event.lengthComputable) {
          return;
        }
        const percent = Math.max(10, Math.round((event.loaded / event.total) * 100));
        setProgress(percent);
      });

      xhr.onload = () => {
        resetProgress();
        let payload = {};
        try {
          payload = JSON.parse(xhr.responseText || "{}");
        } catch (_error) {
          payload = {};
        }

        if (xhr.status >= 200 && xhr.status < 300) {
          showToast(payload.message || "Upload completed.", "success");
          resolve(payload);
          return;
        }

        reject(new Error(payload.error || "Upload failed."));
      };

      xhr.onerror = () => {
        resetProgress();
        reject(new Error("Network error during upload."));
      };

      xhr.send(formData);
    });
  }

  async function loadFiles() {
    try {
      const response = await fetch("/api/files");
      cachedFiles = await response.json();
      renderTable(cachedFiles);
    } catch (_error) {
      showToast("Could not load stored files.", "error");
    }
  }

  async function loadStatus() {
    try {
      const response = await fetch("/api/status");
      const status = await response.json();
      statusStorage.textContent = `${status.storage_mode} | ${formatBytes(status.block_size)} per block`;
      statusExtra.textContent = `${status.total_files} files stored | ${status.encryption} encryption | ${status.integrity} validation | ${status.disk_free_gb} GB free disk`;
    } catch (_error) {
      statusStorage.textContent = window.dashboardConfig.storageMode;
      statusExtra.textContent = `${window.dashboardConfig.encryption} encryption | ${window.dashboardConfig.integrity} validation`;
    }
  }

  function renderTable(files) {
    const query = searchInput.value.trim().toLowerCase();
    const filteredFiles = files.filter((file) => file.filename.toLowerCase().includes(query));

    if (!filteredFiles.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" class="empty-state">
            No files found. Upload a file to test the working website.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = filteredFiles.map((file) => `
      <tr>
        <td>
          <div class="file-meta">
            <strong>${escapeHtml(file.filename)}</strong>
            <span class="file-id">ID ${escapeHtml(file.file_id)}</span>
            <span class="subtle-note">${escapeHtml(file.encryption || "Encrypted")} | ${escapeHtml(file.integrity || "Verified")}</span>
          </div>
        </td>
        <td>
          <strong>${formatBytes(file.size)}</strong>
          <div class="subtle-note">Block size ${formatBytes(file.block_size)}</div>
        </td>
        <td>
          <span class="block-pill">${file.total_blocks} blocks</span>
        </td>
        <td>
          <span class="storage-pill">${escapeHtml(file.storage_mode)}</span>
        </td>
        <td>
          <strong>${escapeHtml(file.uploaded_at_display || file.uploaded_at)}</strong>
          <div class="subtle-note">SHA ${escapeHtml((file.file_sha256 || "").slice(0, 16))}...</div>
        </td>
        <td>
          <div class="button-row">
            <a href="/api/download/${encodeURIComponent(file.file_id)}" class="mini-button download">Download</a>
            <button type="button" onclick="deleteFile('${escapeJs(file.file_id)}')" class="mini-button delete">Delete</button>
          </div>
        </td>
      </tr>
    `).join("");
  }

  function setProgress(percent) {
    progressBar.style.width = `${percent}%`;
    progressText.textContent = `${percent}%`;
  }

  function resetProgress() {
    setProgress(0);
    progressContainer.classList.add("hidden");
  }

  function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    document.body.appendChild(toast);
    requestAnimationFrame(() => toast.classList.add("visible"));
    setTimeout(() => {
      toast.classList.remove("visible");
      setTimeout(() => toast.remove(), 220);
    }, 3000);
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 Bytes";
    const units = ["Bytes", "KB", "MB", "GB"];
    const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
    const value = bytes / (1024 ** index);
    return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
  }

  function escapeHtml(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function escapeJs(value) {
    return String(value).replaceAll("\\", "\\\\").replaceAll("'", "\\'");
  }

  function debounce(func, wait) {
    let timeout;
    return (...args) => {
      clearTimeout(timeout);
      timeout = setTimeout(() => func(...args), wait);
    };
  }
});
