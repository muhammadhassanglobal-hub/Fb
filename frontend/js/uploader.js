import { ApiClient } from './api.js';

export function initUploaderModule(onRefreshCallback) {
  const dropzone = document.getElementById('photoDropzone');
  const fileInput = document.getElementById('productPhotosInput');
  const thumbStrip = document.getElementById('photoThumbStrip');
  const visionForm = document.getElementById('visionUploadForm');
  const resultBox = document.getElementById('aiGeneratedPreviewBox');

  let selectedFiles = [];

  const renderThumbs = () => {
    if (!thumbStrip) return;
    thumbStrip.innerHTML = '';
    selectedFiles.forEach((file) => {
      const reader = new FileReader();
      reader.onload = (ev) => {
        const img = document.createElement('img');
        img.src = ev.target.result;
        img.alt = file.name;
        thumbStrip.appendChild(img);
      };
      reader.readAsDataURL(file);
    });
  };

  if (dropzone && fileInput) {
    dropzone.addEventListener('click', () => fileInput.click());
    dropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      dropzone.classList.add('dragover');
    });
    dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
    dropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropzone.classList.remove('dragover');
      selectedFiles = Array.from(e.dataTransfer.files || []).slice(0, 10);
      renderThumbs();
    });
    fileInput.addEventListener('change', (e) => {
      selectedFiles = Array.from(e.target.files || []).slice(0, 10);
      renderThumbs();
    });
  }

  if (visionForm) {
    visionForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!selectedFiles.length) {
        ApiClient.showToast('Kam az kam 1 product image select karein.', 'warn');
        return;
      }

      const submitBtn = document.getElementById('visionSubmitBtn');
      submitBtn.disabled = true;
      submitBtn.textContent = 'Running Vision AI & Image Hash Modifier...';

      try {
        const fd = new FormData();
        selectedFiles.forEach((f) => fd.append('images', f));
        fd.append('title_hint', document.getElementById('upTitleHint').value);
        fd.append('base_price', document.getElementById('upBasePrice').value);
        fd.append('min_negotiation_price', document.getElementById('upMinPrice').value);
        fd.append('target_cities', document.getElementById('upTargetCities').value);
        fd.append('radius_km', document.getElementById('upRadiusKm').value);
        fd.append('language_choice', document.getElementById('upLanguage').value);
        fd.append('raw_notes', document.getElementById('upRawNotes').value);
        fd.append('cod_available', document.getElementById('upCodToggle').checked ? 'true' : 'false');

        const res = await ApiClient.uploadProductVision(fd);
        ApiClient.showToast(
          `Vision AI Draft Ready! ${res.queued_listings_count} city listings created (${res.mode_applied}).`,
          'success'
        );

        if (resultBox) {
          resultBox.style.display = 'block';
          resultBox.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.6rem;">
              <strong>${res.seo_title}</strong>
              <span class="badge badge-queued">${res.detected_category} • ${res.detected_condition}</span>
            </div>
            <p style="font-size:0.82rem;color:#94a3b8;white-space:pre-line;margin-bottom:0.6rem;">${res.description_roman_urdu}</p>
            <div style="font-size:0.75rem;color:#38bdf8;">
              20 SEO Tags: ${(res.tags || []).join(', ')}
            </div>
          `;
        }
        onRefreshCallback();
      } catch (err) {
        ApiClient.showToast(`Upload error: ${err.message}`, 'error');
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Generate AI Listing & Multi-City Queue';
      }
    });
  }


  const campForm = document.getElementById('autoCampaignForm');
  if (campForm) {
    campForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const btn = document.getElementById('runAutoCampaignBtn');
      btn.disabled = true;
      btn.textContent = 'Generating Unique Titles & Expanding Cities...';
      try {
        const fd = new FormData();
        fd.append('seed_keyword', document.getElementById('campKeyword').value.trim());
        fd.append('category', document.getElementById('campCategory').value);
        fd.append('state_or_region', document.getElementById('campState').value.trim());
        fd.append('tab_count', document.getElementById('campTabCount').value);
        fd.append('base_price', document.getElementById('campPrice').value);
        fd.append('currency', document.getElementById('campCurrency').value);
        fd.append('language_choice', document.getElementById('campLang').value);
        selectedFiles.forEach((f) => fd.append('images', f));

        const res = await ApiClient.createAutoCampaign(fd);
        ApiClient.showToast(
          `Generated ${res.tab_count} unique '${res.seed_keyword}' listings across ${res.state_or_region}!`,
          'success'
        );
        onRefreshCallback();
      } catch (err) {
        ApiClient.showToast(`Campaign error: ${err.message}`, 'error');
      } finally {
        btn.disabled = false;
        btn.textContent = 'Generate 30 Unique Listings';
      }
    });
  }

  // CSV / Excel Bulk Import Form
  const csvForm = document.getElementById('csvBulkImportForm');
  if (csvForm) {
    csvForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fileEl = document.getElementById('bulkCsvFile');
      if (!fileEl.files.length) {
        ApiClient.showToast('CSV ya Excel (.xlsx) file select karein.', 'warn');
        return;
      }
      const fd = new FormData();
      fd.append('file', fileEl.files[0]);
      fd.append('default_cities', document.getElementById('bulkDefaultCities').value);
      fd.append('language_choice', document.getElementById('bulkLanguage').value);

      try {
        const res = await ApiClient.bulkImportCsv(fd);
        ApiClient.showToast(
          `Bulk Imported: ${res.imported_products} products (${res.created_listings} listings)!`,
          'success'
        );
        onRefreshCallback();
      } catch (err) {
        ApiClient.showToast(`Bulk import error: ${err.message}`, 'error');
      }
    });
  }

  // Shopify & WooCommerce Store Sync
  const shopifyForm = document.getElementById('shopifySyncForm');
  if (shopifyForm) {
    shopifyForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData();
      fd.append('store_domain', document.getElementById('shpDomain').value);
      fd.append('access_token', document.getElementById('shpToken').value);
      fd.append('target_cities', document.getElementById('shpCities').value);
      try {
        const res = await ApiClient.syncShopify(fd);
        ApiClient.showToast(`Shopify Synced: ${res.imported} imported, ${res.updated_stock} updated.`, 'success');
        onRefreshCallback();
      } catch (err) {
        ApiClient.showToast(`Shopify error: ${err.message}`, 'error');
      }
    });
  }
}
