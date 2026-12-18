(() => {
  "use strict";
  const root = document.getElementById("collections-workspace");
  if (!root) return;
  const config = JSON.parse(document.getElementById("cl-config").textContent);
  const labels = JSON.parse(document.getElementById("cl-labels").textContent);
  const t = (key) => labels[key] || key;
  const $ = (selector) => root.querySelector(selector);
  const all = (selector) => [...root.querySelectorAll(selector)];
  const peopleDialog = $("#cl-people");
  const editor = $("#cl-editor"), preview = $("#cl-preview"), form = $("#cl-form");
  const deleteDialog = $("#cl-delete-confirm");
  const sourcesDialog = $("#cl-provider-sources");
  [editor, preview, peopleDialog, deleteDialog, sourcesDialog].forEach((dialog) => {
    const outside = (event) => {
      const bounds = dialog.getBoundingClientRect();
      return event.target === dialog && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom);
    };
    let startedOutside = false;
    dialog.addEventListener('pointerdown', (event) => {startedOutside = outside(event);});
    dialog.addEventListener('click', (event) => {
      if (startedOutside && outside(event)) dialog.close();
      startedOutside = false;
    });
  });
  const field = (name) => form.elements.namedItem(name);
  const modelFor = (id) => config.catalog.find((item) => item.id === id);
  const libraryFor = (id) => config.libraries.find((item) => String(item.id) === String(id));
  const storageKey = "vodum.collections.drafts.v1";
  const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
  const runDuration = (run) => {
    if (!run?.finished_at) return null;
    const recorded = run.result?.elapsed_seconds;
    const seconds = recorded != null ? Number(recorded) :
      (Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000;
    if (!Number.isFinite(seconds) || seconds < 0) return null;
    const total = Math.round(seconds);
    const hours = Math.floor(total / 3600), minutes = Math.floor(total % 3600 / 60);
    return [hours ? hours + ' h' : '', minutes ? minutes + ' min' : '',
      total % 60 || !total ? (total % 60) + ' s' : ''].filter(Boolean).join(' ');
  };
  const uid = () => window.crypto.randomUUID ? window.crypto.randomUUID() : "draft-" + [...window.crypto.getRandomValues(new Uint8Array(16))].map((value) => value.toString(16).padStart(2, "0")).join("");
  let drafts = [], localDrafts = [], runs = [], collectionObjects = [], previews = [], examplesVisible = false, step = 0, startStep = 0, editingId = null, duplicateLibrary = null, duplicateSource = null, feedbackTimer, refreshBusy = false, pendingSave = null, saveBusy = false, peopleInstance = null, peopleEditable = false, peopleVersion = 0;

  let franchiseLinkedIds = [];
  let franchiseFilter = 'all';
  const franchisePanel = $('#cl-franchise-panel');
  const normalizeName = (value) => String(value).normalize('NFD').replace(/[̀-ͯ]/g,'').toLocaleLowerCase();
  // Linked lists, plus the parent and enabled sub-lists of a group with a linked list (unticked
  // until chosen). A parent list and its sub-lists form a group, the others follow alphabetically.
  function franchiseGroups() {
    const lists=config.franchise_lists || [];
    const byId=new Map(lists.map((row) => [row.id,row]));
    const parentOf=(row) => row.parent_id && byId.has(row.parent_id) ? row.parent_id : (lists.some((other) => other.parent_id===row.id && other.id!==row.id) ? row.id : null);
    const linkedGroups=new Set(lists.filter((row) => franchiseLinkedIds.includes(row.id)).map(parentOf).filter(Boolean));
    const rows=lists.filter((row) => franchiseLinkedIds.includes(row.id) || (row.enabled && linkedGroups.has(parentOf(row))));
    const groups=new Map(), others=[];
    for (const row of rows) {
      const parent=parentOf(row);
      if (!parent) {others.push(row);continue;}
      if (!groups.has(parent)) groups.set(parent,{id:parent,name:byId.get(parent).name,rows:[]});
      groups.get(parent).rows.push(row);
    }
    const byName=(a,b) => a.name.localeCompare(b.name,undefined,{sensitivity:'base'});
    const sorted=[...groups.values()].sort(byName);
    sorted.forEach((group) => group.rows.sort((a,b) => (a.id===group.id ? -1 : b.id===group.id ? 1 : byName(a,b))));
    return {groups:sorted,others:others.sort(byName)};
  }
  function renderFranchiseLists() {
    const container=form.querySelector('.cl-franchise-lists');
    if (!container) return;
    const {groups,others}=franchiseGroups();
    const row=(item,group) => `<label class="cl-franchise-row${group && item.id!==group.id ? ' cl-franchise-child' : ''}" data-name="${escape(normalizeName(item.name+' '+(group?.name || '')))}" data-types="${escape((item.media_types || []).join(' '))}"><input name="franchise_lists" type="checkbox" value="${escape(item.id)}" ${franchiseLinkedIds.includes(item.id) ? 'checked' : ''}><span>${group && item.id===group.id ? `<strong>${escape(item.name)}</strong>` : escape(item.name)}</span></label>`;
    // The group title is the parent list itself: its box ticks that collection only, never the sub-lists.
    const head=(group) => {
      const parent=group.rows.find((item) => item.id===group.id);
      const box=parent ? `<input name="franchise_lists" type="checkbox" value="${escape(parent.id)}" aria-label="${escape(parent.name)}" ${franchiseLinkedIds.includes(parent.id) ? 'checked' : ''}>` : '';
      return `<summary class="cl-franchise-head" data-name="${escape(normalizeName(group.name))}" data-types="${escape((parent?.media_types || []).join(' '))}"><span class="cl-franchise-arrow" aria-hidden="true">▸</span>${box}<strong>${escape(group.name)}</strong><span class="cl-muted" data-franchise-group-count></span></summary>`;
    };
    container.innerHTML=groups.map((group) => `<details class="cl-franchise-group" data-franchise-group="${escape(group.id)}">${head(group)}${group.rows.filter((item) => item.id!==group.id).map((item) => row(item,group)).join('')}</details>`).join('')
      + (others.length ? `<div class="cl-franchise-others" data-franchise-group="">${others.map((item) => row(item,null)).join('')}</div>` : '')
      || `<p class="cl-muted">${escape(t('franchise_lists_empty'))}</p>`;
    $('#cl-franchise-open').disabled=!(groups.length || others.length);
    filterFranchiseLists();
  }
  function filterFranchiseLists() {
    const container=form.querySelector('.cl-franchise-lists');
    const query=normalizeName($('#cl-franchise-search').value.trim());
    let visible=0;
    const matches=(element) => {
      const input=element.querySelector('input');
      const types=element.dataset.types.split(' ');
      return Boolean(input) && (!query || element.dataset.name.includes(query)) && (franchiseFilter==='all' || (franchiseFilter==='checked' ? input.checked : types.includes(franchiseFilter)));
    };
    container.querySelectorAll('.cl-franchise-row').forEach((label) => {
      const show=matches(label);
      label.hidden=!show;
      if (show) visible+=1;
    });
    container.querySelectorAll('[data-franchise-group]').forEach((group) => {
      const head=group.querySelector('.cl-franchise-head');
      const headShown=Boolean(head) && matches(head);
      if (headShown) visible+=1;
      group.hidden=!headShown && !group.querySelector('.cl-franchise-row:not([hidden])');
      if (group.tagName==='DETAILS' && (query || franchiseFilter!=='all') && !group.hidden) group.open=true;
    });
    $('#cl-franchise-no-results').hidden=Boolean(visible) || !container.querySelector('.cl-franchise-row');
    updateFranchiseCounts();
  }
  function updateFranchiseCounts() {
    const container=form.querySelector('.cl-franchise-lists');
    const inputs=[...container.querySelectorAll('[name="franchise_lists"]')];
    const checked=inputs.filter((input) => input.checked).length;
    const total=t('franchise_lists_count').replace('{selected}',checked).replace('{total}',inputs.length);
    $('#cl-franchise-count').textContent=inputs.length ? total : '';
    $('#cl-franchise-panel-count').textContent=`${checked} / ${inputs.length}`;
    const chips=[];
    container.querySelectorAll('[data-franchise-group]').forEach((group) => {
      const boxes=[...group.querySelectorAll('[name="franchise_lists"]')];
      const count=boxes.filter((input) => input.checked).length;
      const counter=group.querySelector('[data-franchise-group-count]');
      if (counter) counter.textContent=`${count} / ${boxes.length}`;
      const name=group.tagName==='DETAILS' ? group.querySelector('summary strong').textContent : t('franchise_lists_other');
      chips.push(`<span>${escape(name)} · ${count}/${boxes.length}</span>`);
    });
    $('#cl-franchise-groups').innerHTML=chips.join('');
  }
  $('#cl-franchise-open').addEventListener('click',() => {$('#cl-franchise-search').value='';franchiseFilter='all';all('[data-franchise-filter]').forEach((button) => button.setAttribute('aria-pressed',String(button.dataset.franchiseFilter==='all')));filterFranchiseLists();editor.classList.add('cl-editor-beside');franchisePanel.showModal();$('#cl-franchise-search').focus();});
  franchisePanel.addEventListener('close',() => {editor.classList.remove('cl-editor-beside');updateFranchiseCounts();});
  franchisePanel.addEventListener('click',(event) => {
    if (event.target===franchisePanel) {const bounds=franchisePanel.getBoundingClientRect();if (event.clientX<bounds.left || event.clientX>bounds.right || event.clientY<bounds.top || event.clientY>bounds.bottom) franchisePanel.close();return;}
    if (event.target.closest('[data-close-franchises]')) {franchisePanel.close();return;}
    const filter=event.target.closest('[data-franchise-filter]');
    if (filter) {franchiseFilter=filter.dataset.franchiseFilter;all('[data-franchise-filter]').forEach((button) => button.setAttribute('aria-pressed',String(button===filter)));filterFranchiseLists();return;}
    const bulk=event.target.closest('[data-franchise-all]');
    if (bulk) {form.querySelectorAll('.cl-franchise-lists [name="franchise_lists"]').forEach((input) => {input.checked=bulk.dataset.franchiseAll==='1';});filterFranchiseLists();return;}
  });
  franchisePanel.addEventListener('change',(event) => {
    if (franchiseFilter==='checked') updateFranchiseCounts(); else filterFranchiseLists();
  });
  $('#cl-franchise-search').addEventListener('input',filterFranchiseLists);
  let mediaListPage = 0;
  const mediaListPageSize = 8;
  function renderMediaListPicker() {
    const input = $('#cl-media-list-search');
    const normalize = (value) => String(value).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase();
    const query = normalize(input.value.trim());
    const lists = config.franchise_lists || [];
    const selected = lists.find((row) => row.id === field('media_list').value);
    $('#cl-media-list-selected').textContent = selected ? t('media_list_selected')+' · '+selected.name : t('media_list_none');
    const matches = lists.filter((row) => normalize(row.name).includes(query));
    const pages = Math.max(1, Math.ceil(matches.length / mediaListPageSize));
    mediaListPage = Math.max(0,Math.min(mediaListPage,pages-1));
    const offset = mediaListPage*mediaListPageSize;
    $('#cl-media-list-options').innerHTML = matches.slice(offset,offset+mediaListPageSize).map((row) => `<button type="button" data-media-list="${escape(row.id)}" aria-pressed="${row.id===field('media_list').value}" ${row.enabled ? '' : 'disabled'}><strong>${escape(row.name)}</strong>${row.enabled ? '' : `<small>${escape(t('disabled'))}</small>`}</button>`).join('') || `<p class="cl-muted">${escape(t('no_results'))}</p>`;
    $('#cl-media-list-count').textContent = matches.length ? `${offset+1}–${Math.min(offset+mediaListPageSize,matches.length)} / ${matches.length}` : '0 / 0';
    $('#cl-media-list-prev').disabled = mediaListPage===0;
    $('#cl-media-list-next').disabled = mediaListPage>=pages-1;
  }
  $('#cl-media-list-search').addEventListener('input',() => {mediaListPage=0;renderMediaListPicker();});
  $('#cl-media-list-prev').addEventListener('click',() => {mediaListPage--;renderMediaListPicker();});
  $('#cl-media-list-next').addEventListener('click',() => {mediaListPage++;renderMediaListPicker();});
  $('#cl-media-list-options').addEventListener('click',(event) => {
    const button=event.target.closest('[data-media-list]');
    if (!button || button.disabled) return;
    field('media_list').value=button.dataset.mediaList;
    renderMediaListPicker();
    updateName();
    // Preserve keyboard focus after updating the selected appearance.
    [...$('#cl-media-list-options').querySelectorAll('[data-media-list]')].find((node) => node.dataset.mediaList===field('media_list').value)?.focus();
  });
  let attachedLibraryIds = new Set();
  let sharedSettings = config.settings;
  let settingsDirty = false;
  let activitySignature = '';
  const failedPortraits = new Set();
  function portrait(person) {
    const path = person.profile_path;
    const valid = typeof path === 'string' && /^\/[A-Za-z0-9_-]+\.(jpg|png|webp)$/.test(path) && !failedPortraits.has(path);
    return `<span class="cl-person-portrait" aria-hidden="true"><svg viewBox="0 0 40 56"><circle cx="20" cy="17" r="9"/><path d="M4 52v-8a16 16 0 0132 0v8z"/></svg>${valid ? `<img src="/api/collections/portrait?path=${encodeURIComponent(path)}" data-portrait-path="${escape(path)}" alt="" loading="lazy" decoding="async">` : ''}</span>`;
  }
  root.addEventListener('error',(event) => {
    const img = event.target;
    if (img instanceof HTMLImageElement && img.dataset.portraitPath) {failedPortraits.add(img.dataset.portraitPath);img.remove();}
  },true);
  function arrDetails(result) {
    const rows = result.arr_details || [];
    if (!rows.length) return (result.errors || []).some((key) => key.startsWith('collections.arr_media_failed:')) ? `<p class="cl-notice">${escape(t('arr_old_details_missing'))}</p>` : '';
    return rows.map((row) => `<div class="cl-arr-detail" data-severity="${escape(row.severity)}"><strong>${escape(row.title)}${row.tmdb_id ? ' · TMDb '+escape(row.tmdb_id) : ''}</strong><p>${escape(t(row.reason))}${row.server_name ? ' · '+escape(row.server_name) : ''} · ${escape(t('arr_stage.'+row.stage))}${row.http_status ? ' · HTTP '+escape(row.http_status) : ''}${row.error_type ? ' · '+escape(row.error_type) : ''}</p>${row.fields?.length ? `<small>${escape(t('arr_fields'))}: ${escape(row.fields.join(', '))}</small>` : ''}</div>`).join('');
  }
  function streamingDetails(result) {
    const providers = result.diagnostics?.providers || [];
    if (!providers.length) return '';
    const directKinds = ['platform_chart','worldwide_platform_chart','continent_platform_chart','worldwide_tmdb_streaming','continent_tmdb_streaming','country_tmdb_availability','country_tmdb_trending','country_justwatch_popularity'];
    const fallbackKinds = ['justwatch_popularity','worldwide_tmdb_trending'];
    const hasCoverage = providers.some((row) => [...directKinds,...fallbackKinds].includes(row.source_kind));
    const coverage = result.diagnostics?.coverage || {
      direct: providers.filter((row) => directKinds.includes(row.source_kind) && row.count>0).length,
      fallback: providers.filter((row) => fallbackKinds.includes(row.source_kind) && row.count>0).length,
      failed: providers.filter((row) => row.state==='error').length,
    };
    const summary = hasCoverage ? `<p class="cl-muted">${escape(t('streaming_coverage').replace('{direct}',coverage.direct).replace('{fallback}',coverage.fallback).replace('{failed}',coverage.failed))}</p>${!coverage.direct && coverage.fallback ? `<p class="cl-notice">${escape(t('streaming_degraded'))}</p>` : ''}` : '';
    return `${summary}<div class="cl-provider-grid">${providers.map((row) => {
      const failures = [...(row.failures || []),...(row.failure ? [row.failure] : [])];
      if (failures.some((failure) => failure.stage==='title_collision')) return `<article class="cl-provider-card"><header><strong>${escape(row.name || row.id)}</strong><span class="cl-state">${escape(t(row.state))}</span></header><small>${escape(collisionMessage([row.conflict?.title || row.name || row.id]))}</small></article>`;
      return `<article class="cl-provider-card"><header><strong>${escape(row.name || row.id)}</strong><span class="cl-state">${escape(t(row.state))}</span></header>${row.source_kind ? '<p class="cl-muted">'+escape(t('streaming_kind.'+row.source_kind))+'</p>' : ''}<p class="cl-provider-count">${escape(t('provider_results'))}: <strong>${escape(row.count ?? 0)}</strong></p>${failures.map((failure) => `<small>${escape(t('streaming_provider_failed'))} · ${escape(failure.country)} · ${escape(failure.media_type)}${failure.http_status ? ' · HTTP '+escape(failure.http_status) : ''} · ${escape(failure.error_type)}${failure.reason ? ' · '+escape(t(failure.reason)) : ''}${failure.browser ? ' · Chromium: '+escape(failure.browser.stage)+(failure.browser.http_status ? ' · HTTP '+escape(failure.browser.http_status) : '')+' · '+escape(failure.browser.error_type)+(failure.browser.reason ? ' · '+escape(failure.browser.reason) : '') : ''}</small>`).join('')}</article>`;
    }).join('')}</div>`;
  }
  let seasonalCalendar = [], seasonalCalendarVersion = 0;
  let groupChoicesVersion = 0, groupWanted = null;
  // Short feedback shown on the row next to its Run button.
  const rowNotices = {};
  const groupLabels = new Map();
  const tributeNames = {fr:'En hommage à …',en:'In tribute to …',de:'In Erinnerung an …',es:'En homenaje a …',it:'In omaggio a …'};
  const itemLibraries = (item) => (item.libraries || [item.library]).map(libraryFor).filter(Boolean);
  function updateName() {
    const memoria = field('model').value === 'memoria';
    field('name').readOnly = true;
    const spotlightNames = {fr:'Sélection du moment 🍿',en:'In the spotlight 🍿',de:'Im Rampenlicht 🍿',es:'En primer plano 🍿',it:'In primo piano 🍿'};
    const countryModel = field('model').value === 'streaming_country';
    const countryName = config.streaming_names[field('language').value][field('country').value];
    field('name').value = field('model').value === 'seasonal' ? config.seasonal_names[field('language').value][field('country').value] : field('model').value === 'recent_releases' ? config.recent_names[field('language').value][field('country').value] : field('model').value === 'streaming_worldwide' ? config.region_names[field('language').value][field('region').value || 'worldwide'] : countryModel ? countryName : memoria ? tributeNames[field('language').value] : field('model').value==='spotlight' ? spotlightNames[field('language').value] : t('model.'+field('model').value);
    if (field('model').value === 'platforms') field('name').value=t('model.platforms')+' · '+(field('country').selectedOptions?.[0]?.textContent || field('country').value);
    if (field('model').value === 'awards') {
      const period=field('award_period').value || 'latest';
      const winners={fr:'Lauréats',en:'Winners',de:'Preisträger',es:'Ganadores',it:'Vincitori'};
      const latest={fr:'Dernière édition',en:'Latest edition',de:'Letzte Ausgabe',es:'Última edición',it:'Ultima edizione'};
      const allYears={fr:'Toutes les années',en:'All years',de:'Alle Jahre',es:'Todos los años',it:'Tutti gli anni'};
      const language=field('language').value;
      field('name').value=config.awards_names[language][field('award').value || 'oscars']+' · '+winners[language]+' · '+(period==='latest' ? latest[language] : period==='all' ? allYears[language] : period);
    }
    if (field('model').value === 'top_country') field('name').value = config.top_country_names[field('language').value][field('country_chart').value || 'top'][field('country').value];
    if (field('model').value === 'media_list') field('name').value = (config.franchise_lists || []).find((row) => row.id===field('media_list').value)?.name || t('model.media_list');
    if (field('model').value === 'hidden_gems') field('name').value = config.hidden_gems_names[field('language').value];
    if (field('model').value === 'family') field('name').value = config.family_names[field('language').value];
    if (field('model').value === 'recently_added') field('name').value = config.recently_added_names[field('language').value];
    if (field('model').value === 'kids') field('name').value = config.kids_names[field('language').value][field('kids_chart').value || 'top'][field('country').value];
    const animeProvider = field('model').value;
    if (['myanimelist','anilist'].includes(animeProvider)) {
      const input = field(animeProvider+'_chart');
      const selected = input.value || 'tv';
      const charts = config.anime_charts[field('language').value];
      input.replaceChildren(...charts.map((chart) => new Option(chart.label, chart.id)));
      input.value = selected;
      const chart = charts.find((option) => option.id === selected);
      const library = libraryFor(field('library').value);
      field('name').value = (animeProvider === 'anilist' ? 'AniList' : 'MyAnimeList')+' · '+(library?.media_type === 'movie' ? chart.movie_label : chart.label);
    }
    if (field('model').value === 'imdb') {
      const selected = field('imdb_chart').value || 'top';
      const charts = config.imdb_charts[field('language').value];
      field('imdb_chart').replaceChildren(...charts.map((chart) => new Option(chart.label,chart.id)));
      field('imdb_chart').value = selected;
      field('name').value = 'IMDb · '+charts.find((chart) => chart.id === selected).label;
    }
    if (field('model').value === 'tmdb') {
      const selected = field('tmdb_chart').value || 'top_movies';
      const charts = config.tmdb_charts[field('language').value];
      field('tmdb_chart').replaceChildren(...charts.map((chart) => new Option(chart.label,chart.id)));
      field('tmdb_chart').value = selected;
      field('name').value = 'TMDb · '+charts.find((chart) => chart.id === selected).label;
    }
    if (['streaming_country','streaming_worldwide','kids','top_country'].includes(field('model').value) && field('content_language')?.value) field('name').value += ' · '+((config.content_language_names || {})[field('language').value] || (config.content_language_names || {}).en || config.content_languages)[field('content_language').value];
  }
  function updatePrerequisites() {
    const mal = field('model').value === 'myanimelist';
    const warning = $('#cl-editor-key-warning');
    $('#cl-editor-key-message').textContent = t('credential_prerequisite_hint').replace('{credential}', mal ? 'Client ID MyAnimeList' : 'TMDb').replace('{model}', t('model.' + field('model').value));
    if (mal) {
      warning.hidden = Boolean(sharedSettings.has_myanimelist_key);
      return;
    }
    warning.hidden = Boolean(sharedSettings.has_tmdb_key) || field('model').value === 'seasonal' && field('seasonal_source').value === 'local' || ['recently_added','family','continents','myanimelist','anilist','genres','decades','quality'].includes(field('model').value) || !['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(field('model').value);
  }
  function renderSettings(settings) {
    sharedSettings = settings;
    if (!settingsDirty) $('#cl-settings-form [name=suppress_empty]').checked = settings.suppress_empty !== false;
    // The TMDb and MyAnimeList keys are set in Settings > External services.
    updatePrerequisites();
  }
  function updateEditorLock() {
    const locked = Boolean(editingId && drafts.find((item) => item.id === editingId)?.locked);
    $('#cl-editor-busy').hidden = !locked;
    $('#cl-save').disabled = saveBusy;
  }
  async function stopInstance(id) {
    await api('/api/collections/'+encodeURIComponent(id)+'/stop',{});
    notify(t('stop_requested'),{persistent:true});
    await refresh();
  }
  function updateLimit() {const wholeLibrary = ['genres','decades','quality','sagas'].includes(field('model').value); $('#cl-limit-field').hidden = wholeLibrary; $('#cl-name-field').hidden = wholeLibrary; if (field('model').value === 'franchises' || wholeLibrary) {field('all_media').checked = true; field('all_media').disabled = true;} field('limit').disabled = field('all_media').checked; if (!field('all_media').checked && Number(field('limit').value)<1) field('limit').value = '30';}
  function notify(message, {error = false, persistent = false, configure = false, focus = false} = {}) {
    const node = $("#cl-feedback");
    const openDialog = editor.open ? editor : preview.open ? preview : peopleDialog.open ? peopleDialog : null;
    if (openDialog) openDialog.querySelector('.cl-dialog-body').prepend(node);
    else root.insertBefore(node,$('#cl-panel-catalog'));
    $('#cl-feedback-message').textContent = message;
    $('#cl-feedback-resume').hidden = !pendingSave;
    $('#cl-feedback-settings').hidden = !configure;
    node.dataset.kind = error ? 'error' : 'success';
    node.setAttribute('role',error ? 'alert' : 'status');
    node.setAttribute('aria-live',error ? 'assertive' : 'polite');
    node.hidden = false;
    window.clearTimeout(feedbackTimer);
    if (!persistent && !pendingSave) feedbackTimer = window.setTimeout(() => {node.hidden = true;}, 6000);
    if (focus) {node.focus();node.scrollIntoView({block:'center',behavior:'smooth'});}
  }

  try {
    const stored = JSON.parse(window.localStorage.getItem(storageKey) || "[]");
    if (!Array.isArray(stored) || stored.some((item) => !item || typeof item.id !== "string" || !modelFor(item.model) || typeof item.name !== "string" || !["published", "private", "arr"].includes(item.mode))) {
      throw new Error("Invalid collection draft storage");
    }
    localDrafts = stored.map((item) => ({...item,local:true}));
  } catch (error) {
    console.error("[vodum] collection draft storage could not be read", error);
    notify(t("invalid_storage"));
  }

  drafts = [...(config.instances || []), ...localDrafts];

  async function api(path, payload, {readOnly = !payload, timeoutMs = 15000} = {}) {
    let response;
    const controller = readOnly ? new AbortController() : null;
    const timeout = controller ? window.setTimeout(() => controller.abort(),timeoutMs) : null;
    try {
    try {response = await fetch(path, {method:payload ? "POST" : "GET", credentials:"same-origin", cache:"no-store",
      ...(controller ? {signal:controller.signal} : {}),
      headers:{"Content-Type":"application/json","Accept":"application/json", "X-CSRF-Token":document.querySelector('meta[name="csrf-token"]').content},
      ...(payload ? {body:JSON.stringify(payload)} : {})});}
    catch (cause) {const error = new Error(t('request_failed'));error.transient = cause instanceof TypeError || cause.name === 'AbortError';throw error;}
    if (response.redirected) throw new Error(t('session_expired'));
    let data;
    try {data = await response.json();}
    catch (cause) {const error = new Error(t('request_failed') + ` (HTTP ${response.status})`);error.transient = cause.name === 'AbortError' || cause instanceof TypeError;throw error;}
    if (!response.ok || !data.ok) {
      const code = String(data.error || 'request_failed').replace(/^collections\./,'');
      const error = new Error(labels[code] || t('request_failed') + ` (HTTP ${response.status})`);
      error.code = code;
      error.transient = response.status >= 500;
      error.rejected = response.status === 400 || response.status === 409;
      throw error;
    }
    return data;
    } finally {if (timeout !== null) window.clearTimeout(timeout);}
  }

  const activeCollectionStates = new Set(['running', 'queued', 'stopping']);
  let refreshFailures = 0, refreshAfter = 0;
  async function refresh({reportError = true, background = false} = {}) {
    if (refreshBusy || document.hidden) return;
    if (background && Date.now() < refreshAfter) return;
    refreshBusy = true;
    try {
      const data = await api('/api/collections?compact=1');
      drafts = [...data.instances, ...localDrafts];
      runs = data.runs;
      previews = data.previews || [];
      countSnapshots = data.counts || {};
      const previousObjects = new Map(collectionObjects.map((object) => [object.id,object]));
      collectionObjects = (data.objects || []).map((object) => {
        const previous = previousObjects.get(object.id);
        return previous && previous.publication_run_id === object.publication_run_id && previous.publication && !previous.publication.media_compact ? {...object,publication:previous.publication} : object;
      });
      const nextActivity = data.instances.map((item) => item.id+':'+item.state).join('|');
      if (activitySignature !== nextActivity) {
        activitySignature = nextActivity;
        document.dispatchEvent(new Event('vodum:task-activity-changed'));
      }
      renderSettings(data.settings);
      const inventory = data.inventory || {};
      $('#cl-inventory-refresh').disabled = ['running','queued'].includes(inventory.task?.status);
      $('#cl-inventory-status').innerHTML = (inventory.last_run ? `<p class="cl-muted">${escape(t('phase.inventory'))} · ${escape(inventory.last_run.duration_seconds ?? '…')} s</p>` : '')+
        (inventory.task?.next_run ? `<p class="cl-muted">${escape(t('inventory_next'))}: ${escape(new Date(inventory.task.next_run).toLocaleString())}</p>` : '')+
        (inventory.libraries || []).map((row) => `<p class="cl-muted"><strong>${escape(row.server_name)} / ${escape(row.name)}</strong> · ${escape(t(row.state==='ready' ? 'inventory_ready' : row.state==='running' ? 'running' : row.state==='error' ? 'error' : 'inventory_waiting'))} · ${escape(row.media_count ?? 0)} · ${escape(row.duration_seconds ?? '—')} s${row.completed_at ? ' · '+escape(new Date(row.completed_at).toLocaleString()) : ''}${row.last_error ? '<br>'+escape(t(row.last_error.replace(/^collections\./,''))) : ''}</p>`).join('');
      renderRows();
      renderHistory();
      updateEditorLock();
      if (peopleDialog.open && peopleInstance) refreshPeople();
      const hasActiveJob = data.instances.some((item) => activeCollectionStates.has(item.state)) ||
        activeCollectionStates.has(inventory.task?.status);
      refreshFailures = 0;
      refreshAfter = Date.now() + (hasActiveJob ? 0 : 10000);
      return true;
    } catch (error) {
      refreshFailures += 1;
      refreshAfter = Date.now() + Math.min(60000,10000 * 2 ** Math.min(refreshFailures-1,3));
      if (refreshFailures === 1) (error.transient ? console.warn : console.error)('[vodum] collection state refresh failed',error);
      if (reportError && !pendingSave) notify(error.message,{error:true});
      return false;
    } finally {refreshBusy = false;}
  }

  let countSnapshots = {};
  const expandedHistory = new Set();
  const historyLoads = new Set();
  const previewMedia = new Map();
  // The configuration whose Preview was just clicked: shown first in History.
  let historyFocus = null, historyScroll = false;
  root.addEventListener('toggle', async (event) => {
    const key = event.target.dataset.historyKey;
    if (key) {
      if (event.target.open) expandedHistory.add(key); else expandedHistory.delete(key);
      const summary = event.target.querySelector('summary');
      if (summary) summary.textContent = event.target.open ? t('history_show_less') : t('history_show_more')+' ('+event.target.dataset.moreCount+')';
      if (event.target.open && key.startsWith('preview:')) {
        // A preview's collection lists its first titles; the rest is read on demand.
        const [, runId] = key.split(':');
        const preview = previews.find((row) => String(row.id) === runId);
        const person = preview?.people.find((row) => key === 'preview:'+runId+':'+row.person_key);
        if (person?.media_compact && !previewMedia.has(key) && !historyLoads.has(key)) {
          historyLoads.add(key);
          try {
            const data = await api('/api/collections/runs/'+encodeURIComponent(runId)+'/preview?person='+encodeURIComponent(person.person_key));
            previewMedia.set(key,data.media || []);
          } catch (error) {notify(error.message,{error:true});}
          finally {historyLoads.delete(key);}
          renderHistory();
        } else if (!event.target.querySelector('section, .cl-history-media-row')) renderHistory();
      } else if (event.target.open) {
        const objects = collectionObjects.filter((object) => object.group_id+':'+object.person_key===key && object.publication?.media_compact);
        if (objects.length && !historyLoads.has(key)) {
          historyLoads.add(key);
          try {
            await Promise.all(objects.map(async (object) => {
              const data = await api('/api/collections/objects/'+encodeURIComponent(object.id)+'/publication');
              const current = collectionObjects.find((row) => row.id===object.id);
              if (current && current.publication_run_id===data.run_id) current.publication=data.publication;
            }));
            renderHistory();
          } catch (error) {notify(error.message,{error:true});}
          finally {historyLoads.delete(key);}
        }
      }
    }
  }, true);
  function collisionTitles(warnings) {
    const prefix = 'collections.title_collision:';
    return [...new Set((warnings || []).filter((code) => typeof code === 'string' && code.startsWith(prefix) && code.length > prefix.length).map((code) => code.slice(prefix.length)))];
  }
  function collisionMessage(titles) {return t('title_collision_named').replace('{titles}', titles.join(', '));}
  function renderHistory() {
    const renderMedia = (row) => `<div class="cl-history-media-row"><span>${escape(row.title)}${row.sources?.length ? `<small>${row.sources.map((source) => escape(source)+' #'+escape(row.ranks_by_source?.[source] || '—')).join(' · ')}</small>` : ''}</span><span class="cl-muted">${escape(row.media_type==='movie' ? t('movies') : row.media_type==='tv' ? t('shows') : row.media_type || '')}</span><span class="cl-history-status" data-status="${escape(row.arr_status)}">${escape(t('arr_status.'+row.arr_status))}</span></div>`;
    const cards = new Map();
    // Remote objects are the source of truth: previews and attempts never
    // create a history card. A paired movie/TV configuration shares one tribute.
    collectionObjects.forEach((object) => {
      const identity = object.group_id+':'+object.person_key;
      if (!cards.has(identity)) cards.set(identity,{...object, members:[]});
      cards.get(identity).members.push(object);
    });
    const content = [...cards.values()].map((card) => {
      const media = new Map(), libraries = new Set(), diagnostics = [];
      let present = 0, missing = 0, deferredMedia = 0, arrRequests = 0;
      card.members.forEach((object) => {
        libraries.add(object.library_name);
        const history = runs.filter((run) => run.instance_id===object.instance_id && run.kind!=='preview');
        const publication = object.publication || history.flatMap((run) => (run.result?.people || []).filter((person) => person.person_key===object.person_key && person.published===true))[0];
        const rows = publication?.media || (publication?.selected || []).map((title) => ({title,media_type:object.library_name,present:true,arr_status:'not_needed'}));
        if (publication?.media_compact) deferredMedia += Math.max(0,publication.media_total-rows.length);
        arrRequests += Number(publication?.arr_requests ?? rows.filter((row) => row.arr_status==='added').length);
        present += Number(publication?.present ?? rows.filter((row) => row.present===true || row.arr_status==='not_needed').length);
        missing += Number(publication?.missing ?? rows.filter((row) => row.present!==true && row.arr_status!=='not_needed').length);
        rows.forEach((row) => media.set((row.media_type || object.library_name)+':'+(row.tmdb_id || row.library_item_ids?.join(',') || row.title),row));
        const latest = history[0];
        if (latest) {
          const collided = collisionTitles(latest.result?.warnings);
          const messages = [...new Set([...(latest.result?.errors || []),...(latest.result?.warnings || [])].map((message) => message.split(':')[0]==='collections.title_collision' && collided.length ? collisionMessage(collided) : t(message.split(':')[0].replace(/^collections\./,''))))];
          diagnostics.push(`<p class="cl-muted">${escape(object.library_name)} · ${escape(t(latest.state))} · ${escape(new Date(latest.started_at).toLocaleString())}</p>${messages.length ? `<p class="cl-notice">${messages.map(escape).join(' · ')}</p>` : ''}`);
        }
      });
      const rows = [...media.values()];
      const key = card.group_id+':'+card.person_key;
      const expanded = expandedHistory.has(key);
      let retention = '';
      if (card.model === 'memoria') {
        const deadlines = card.members.map((object) => object.expires_at ? Date.parse(object.expires_at) : NaN).filter(Number.isFinite);
        if (deadlines.length) {
          const deadline = Math.min(...deadlines);
          const days = Math.max(0, Math.ceil((deadline - Date.now()) / 86400000));
          const remaining = days === 0 ? t('tribute_expired_pending') : t(days === 1 ? 'tribute_day_remaining' : 'tribute_days_remaining').replace('{days}', String(days));
          retention = `<p class="cl-notice">${escape(remaining)} · ${escape(t('expires_at'))} ${escape(new Date(deadline).toLocaleString())}</p>`;
        }
      }
      return `<article class="cl-arr-box cl-history-run" data-configuration-id="${escape(card.group_id)}"><p class="cl-muted">${escape(card.configuration_name)} · ${escape([...libraries].join(' / '))}</p><section class="cl-history-person"><div class="cl-person-heading">${card.model==='memoria' ? portrait(card) : ''}<strong>${escape(card.title)}</strong></div>${retention}<p class="cl-muted">${escape(t('present'))}: ${present} · ${escape(t('missing'))}: ${missing} · ${escape(t('arr_requests'))}: ${arrRequests}</p>${rows.length ? `<div class="cl-history-media">${rows.slice(0,5).map(renderMedia).join('')}${rows.length+deferredMedia>5 ? `<details class="cl-history-more" data-more-count="${rows.length+deferredMedia-5}" data-history-key="${escape(key)}" ${expanded ? 'open' : ''}><summary>${escape(expanded ? t('history_show_less') : t('history_show_more')+' ('+(rows.length+deferredMedia-5)+')')}</summary>${expanded ? rows.slice(5).map(renderMedia).join('') : ''}</details>` : ''}</div>` : `<p class="cl-muted">${escape(t('history_no_media'))}</p>`}</section>${diagnostics.length ? `<details class="cl-history-debug"><summary>${escape(t('history_executions'))}</summary>${diagnostics.join('')}</details>` : ''}</article>`;
    }).join('');
    // Previews and dry runs publish nothing: their last result is shown apart,
    // until a real run of the configuration replaces it.
    const focusItem = historyFocus && drafts.find((item) => String(item.id) === historyFocus);
    const focused = (row) => historyFocus !== null && String(row.group_id) === historyFocus;
    // Only a preview is labelled as one: a scheduled run may be the one running.
    const runningKind = focusItem && runs.find((run) => String(run.group_id) === historyFocus && !run.finished_at)?.kind;
    const pending = focusItem && activeCollectionStates.has(focusItem.state) ? `<article class="cl-arr-box cl-history-run cl-history-preview is-focus" data-configuration-id="${escape(focusItem.id)}"><p class="cl-muted">${escape(focusItem.name)} · ${runningKind === 'preview' ? `<span class="cl-origin-badge">${escape(t('preview'))}</span> · ` : ''}${escape(t(focusItem.state === 'queued' ? focusItem.queue_state || 'queued' : focusItem.state))}</p></article>` : '';
    const previewContent = pending + [...previews].sort((a,b) => focused(b) - focused(a)).map((preview) => {
      const sections = preview.people.map((person) => {
        const key = 'preview:'+preview.id+':'+person.person_key;
        const rows = previewMedia.get(key) || person.media || [];
        const more = (previewMedia.has(key) ? rows.length : person.media_total ?? rows.length) - 5;
        const expanded = expandedHistory.has(key);
        return `<section class="cl-history-person"><div class="cl-person-heading">${preview.model==='memoria' ? portrait(person) : ''}<strong>${escape(person.title)}</strong></div><p class="cl-muted">${escape(t('present'))}: ${Number(person.present) || 0} · ${escape(t('missing'))}: ${Number(person.missing) || 0} · ${escape(t('arr_requests'))}: ${Number(person.arr_requests) || 0}</p>${rows.length ? `<div class="cl-history-media">${rows.slice(0,5).map(renderMedia).join('')}${more>0 ? `<details class="cl-history-more" data-more-count="${more}" data-history-key="${escape(key)}" ${expanded ? 'open' : ''}><summary>${escape(expanded ? t('history_show_less') : t('history_show_more')+' ('+more+')')}</summary>${expanded ? rows.slice(5).map(renderMedia).join('') : ''}</details>` : ''}</div>` : `<p class="cl-muted">${escape(t('history_no_media'))}</p>`}</section>`;
      });
      const key = 'preview:'+preview.id;
      const expanded = expandedHistory.has(key);
      const extra = sections.length-5;
      return `<article class="cl-arr-box cl-history-run cl-history-preview${focused(preview) ? ' is-focus' : ''}" data-configuration-id="${escape(preview.group_id)}"><p class="cl-muted">${escape(preview.configuration_name)} · ${escape(preview.library_name)} · <span class="cl-origin-badge">${escape(t(preview.dry_run ? 'origin_dry_run_badge' : 'preview'))}</span> · ${escape(new Date(preview.finished_at).toLocaleString())}</p>${activeCollectionStates.has(drafts.find((item) => String(item.id) === String(preview.group_id))?.state) ? '' : `<button type="button" class="cl-button" data-preview-rerun="${escape(preview.group_id)}">${escape(t('preview_rerun'))}</button>`}<p class="cl-notice">${escape(t('preview_no_changes'))}</p>${sections.slice(0,5).join('')}${extra>0 ? `<details class="cl-history-more" data-more-count="${extra}" data-history-key="${escape(key)}" ${expanded ? 'open' : ''}><summary>${escape(expanded ? t('history_show_less') : t('history_show_more')+' ('+extra+')')}</summary>${expanded ? sections.slice(5).join('') : ''}</details>` : ''}</article>`;
    }).join('');
    $('#cl-history-results').innerHTML = previewContent + content;
    $('#cl-history-empty').hidden = Boolean(previewContent || content);
    const target = historyScroll && !$('#cl-panel-history').hidden && $('#cl-history-results').querySelector('.is-focus');
    if (target) {historyScroll = false; target.scrollIntoView({block:'start', behavior:'smooth'});}
  }

  function tab(id) {
    if (id !== 'settings') hideCollectionSecrets();
    if (id !== 'history') historyFocus = null;
    all("[data-tab]").forEach((button) => {
      const selected = button.dataset.tab === id;
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    ["catalog", "instances", "lists", "history", "settings"].forEach((name) => {$("#cl-panel-" + name).hidden = name !== id;});
  }
  function showPreview(id) {
    historyFocus = String(id);
    historyScroll = true;
    tab('history');
    renderHistory();
  }
  $('#cl-history-results').addEventListener('click',async (event) => {
    const button = event.target.closest('[data-preview-rerun]');
    if (!button) return;
    button.disabled = true;
    try {
      await api('/api/collections/'+encodeURIComponent(button.dataset.previewRerun)+'/run',{kind:'preview'});
      notify(t('run_queued'));
      showPreview(button.dataset.previewRerun);
      await refresh();
    } catch (error) {notify(error.message,{error:true,persistent:true});button.disabled = false;}
  });

  all("[data-tab]").forEach((button, index, tabs) => {
    button.addEventListener("click", () => tab(button.dataset.tab));
    button.addEventListener("keydown", (event) => {
      let target;
      if (event.key === "ArrowRight") target = (index + 1) % tabs.length;
      if (event.key === "ArrowLeft") target = (index + tabs.length - 1) % tabs.length;
      if (event.key === "Home") target = 0;
      if (event.key === "End") target = tabs.length - 1;
      if (target !== undefined) {event.preventDefault(); tabs[target].click(); tabs[target].focus();}
    });
  });

  $("#cl-catalog-search").addEventListener("input", (event) => {
    const query = event.target.value.trim().toLocaleLowerCase();
    let visible = 0;
    all("[data-model-card]").forEach((card) => {
      card.hidden = !card.dataset.search.toLocaleLowerCase().includes(query);
      if (!card.hidden) visible++;
    });
    $("#cl-no-models").hidden = visible > 0;
  });

  function examples() {
    return ["memoria", "seasonal", "streaming_country"].map((model, index) => ({
      id: "example-" + model, model, name: t("model." + model), library: "",
      mode: ["published", "private", "arr"][index], frequency: "daily", language: "fr", country: "FR",
      limit: modelFor(model).default_limit, sort: modelFor(model).default_sort, priority: (index + 1) * 10,
      retention: 7, credits: "actors_directors", events: ["halloween"], period: "30",
      arr_enabled: index === 2, arr_server: "", example: true,
    }));
  }

  const sourceNote = (model) => model === "media_list" ? t("media_list_source") : ["franchises","seasonal"].includes(model) ? "" : t(["myanimelist","anilist"].includes(model) ? model+"_source" : model === "hidden_gems" ? "hidden_gems_source" : model === "platforms" ? "platforms_source" : model === "continents" ? "continents_source" : ["genres","decades","quality","sagas"].includes(model) ? model+"_source" : model === "franchises" ? "franchises_source" : model === "top_country" ? "top_country_source" : model === "awards" ? "awards_source" : model === "family" ? "family_source" : model === "tmdb" ? "tmdb_source" : model === "kids" ? "kids_source" : model === "recently_added" ? "recently_added_source" : model === "imdb" ? "imdb_source" : model === "memoria" ? "memoria_source" : model === "recent_releases" ? "releases_source" : model === "spotlight" ? "spotlight_source" : model === "streaming_country" ? "streaming_source" : model === "streaming_worldwide" ? "worldwide_source" : "source_pending");

  function summary(item) {
    const model = modelFor(item.model), library = libraryFor(item.library);
    const values = [
      [t("target_library"), itemLibraries(item).map((row) => `${row.server_name} · ${row.name}`).join(" / ") || (item.example ? t("example_library") : t("invalid_library"))],
      [t("mode"), t("mode." + (item.mode === "published" && item.visibility && !Object.values(item.visibility).some(Boolean) ? "private" : item.mode))], [t("language"), String(item.language || "").toUpperCase()],
      [t("frequency"), t(item.frequency)], ...(["genres","decades","quality","sagas"].includes(item.model) ? [] : [[t("limit"), item.limit === 0 ? t("all_media") : item.limit]]),

    ];

    if (item.mode === 'published') for (const key of ['home','shared','recommended']) values.push([t('visibility_'+key),(item.visibility?.[key] ?? true) ? t('enabled') : t('disabled')]);
    if (!['recent_releases','recently_added','family','continents','myanimelist','anilist','genres','decades','quality','sagas'].includes(item.model) && !(item.model === 'seasonal' && item.seasonal_source === 'local')) values.push([t('arr_title'),item.arr_enabled ? t('arr_on') : t('arr_off')]);
    if (item.model === 'media_list') values.push([t('media_list_select'),(config.franchise_lists || []).find((row) => row.id===item.media_list)?.name || item.media_list]);
    if (item.model === 'franchises') values.push([t('franchise_lists'),(config.franchise_lists || []).filter((row) => Array.isArray(item.franchise_lists) ? item.franchise_lists.includes(row.id) : row.is_vodum).map((row) => row.name).join(' / ')]);
    if (item.model === 'platforms') values.push([t('platforms_select'),(item.platforms || []).map((key) => config.platform_options[key] || key).join(' / ')]);
    if (['genres','decades'].includes(item.model)) values.push([t(item.model+'_select'),(item[item.model] || []).length ? item[item.model].map((key) => groupLabels.get(key) || key).join(' / ') : t('group_all_values')]);
    if (item.model === 'quality') values.push([t('qualities_select'),(item.qualities || []).map((key) => t('quality_tier.'+key)).join(' / ')]);
    if (item.frequency === 'custom') values.push([t('cron'),item.schedule]);
    if (['kids','family','top_country'].includes(item.model) && item.required_audio_language) values.push([t('required_audio_language'),config.content_languages[item.required_audio_language] || item.required_audio_language]);
    if (item.model === 'awards') values.push([t('awards_award'),config.awards_options.find((award)=>award.id===item.award)?.label || item.award],[t('awards_period'),item.award_period==='latest' ? t('awards_latest') : item.award_period==='all' ? t('awards_all') : item.award_period]);
    if (item.model === 'hidden_gems') values.push([t('minimum_rating'),item.minimum_rating ?? 7.5],[t('minimum_votes'),item.minimum_votes ?? 200],[t('maximum_popularity'),item.maximum_popularity ?? 10]);
    if (item.model === 'top_country') values.push([t('country_chart'),t(item.country_chart === 'popular' ? 'country_popular' : 'country_top')],[t('minimum_votes'),item.minimum_votes ?? 100]);
    if (item.model === 'kids') values.push([t('kids_chart'),t(item.kids_chart === 'latest' ? 'kids_latest' : 'kids_top')]);
    if (['myanimelist','anilist'].includes(item.model)) {
      const key = item.model+'_chart';
      values.push([t(key),config.anime_charts[item.language].find((chart) => chart.id === item[key])?.label || item[key]]);
    }
    if (item.model === 'imdb') values.push([t('imdb_chart'),config.imdb_charts[item.language].find((chart) => chart.id === item.imdb_chart)?.label || item.imdb_chart]);
    if (item.model === 'tmdb') values.push([t('tmdb_chart'),config.tmdb_charts[item.language].find((chart) => chart.id === item.tmdb_chart)?.label || item.tmdb_chart]);
    values.push([t('enabled_label'), t(item.enabled ? 'enabled' : 'disabled')]);
    if (["streaming_country","streaming_worldwide","kids","awards","top_country"].includes(item.model) && item.content_language) values.push([t("content_language"), config.content_languages[item.content_language] || item.content_language]);
    if (item.model === "streaming_worldwide") values.push([t("region"), item.region || "worldwide"]);
    if (["streaming_country", "recent_releases", "seasonal", "kids", "top_country", "platforms"].includes(item.model)) values.push([t(item.model === 'top_country' ? 'origin_country' : 'country'), item.country || "—"]);
    if (item.model === 'sagas') values.push([t('sagas_min_items'),item.min_items ?? 2],[t('sagas_dry_run'),t(item.dry_run === false ? 'disabled' : 'enabled')],[t('sagas_replace_origin'),t(item.replace_origin === false ? 'disabled' : 'enabled')]);
    if (item.mode !== "arr" && !["genres","decades","quality","sagas"].includes(item.model)) values.push([t("sort"), hasJellyfinLibrary(item.libraries || [item.library]) ? t("jellyfin_sort_unavailable") : t("sort." + item.sort)]);
    if (item.mode !== "arr") values.push([t("priority"), item.priority]);
    if (item.model === "memoria") values.push([t("retention"), item.retention],[t("max_people"),item.max_people || 4],[t("min_popularity"),item.min_popularity ?? 25]);
    if (item.model === "seasonal") {
      values.push([t("seasonal_selection"),t("seasonal_source."+(item.seasonal_source || "both"))]);
      (item.events || []).forEach((event) => {const row = seasonalCalendar.find((entry) => entry.id === event);values.push([row?.name || t("event."+event),row?.available ? `${row.date} · ${row.start} → ${row.end}` : t("seasonal_event_unavailable")]);});
    }
    if (item.model === "spotlight") values.push([t("spotlight_retention"),item.retention],[t("spotlight_window"),item.release_window_days],[t("spotlight_min_score"),item.min_score],[t("spotlight_audio"),item.audio_language]);
    return `<div class="cl-review-title"><span aria-hidden="true">${escape(model.glyph)}</span><div><strong>${escape(item.name)}</strong><small>${escape(t("model." + item.model))} · ${escape(t(item.local ? "draft" : "configuration"))}</small></div></div><dl class="cl-review-list">${values.map(([label, value]) => `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join("")}</dl>${sourceNote(item.model) ? `<p class="cl-muted">${escape(sourceNote(item.model))}</p>` : ''}`;
  }

  function renderRows() {
    const rows = [...drafts, ...(examplesVisible ? examples() : [])]
      .sort((a,b) => Number(['running','stopping'].includes(b.state)) - Number(['running','stopping'].includes(a.state)) || Number(a.priority ?? 10) - Number(b.priority ?? 10));
    const activity = $('#cl-collection-activity');
    if (activity) {
      const active = drafts.filter((item) => ['running','stopping'].includes(item.state));
      const queued = drafts.filter((item) => item.state === 'queued');
      activity.hidden = false;
      activity.textContent = [active.length ? t('running')+': '+active.map((item) => item.name).join(', ') : t('none_running'), queued.length ? t('waiting')+': '+queued.length : ''].filter(Boolean).join(' · ');
      const lastRun = runs.find((run) => !['visibility','preview'].includes(run.kind) && run.finished_at);
      if (lastRun) activity.textContent += ' · '+t('last_activity')+': '+lastRun.name+' · '+t(lastRun.state)+' · '+new Date(lastRun.finished_at).toLocaleString()+(lastRun.result?.elapsed_seconds != null ? ' · '+lastRun.result.elapsed_seconds+' s' : '');
    }
    $("#cl-tab-count").textContent = drafts.length;
    $("#cl-table-wrap").hidden = rows.length === 0;
    $("#cl-empty").hidden = rows.length > 0;
    $("#cl-example-notice").hidden = !examplesVisible;
    $("#cl-examples").textContent = t(examplesVisible ? "hide_examples" : "show_examples");
    $("#cl-rows").innerHTML = rows.map((item) => {
      const library = libraryFor(item.library);
      const libraryText = itemLibraries(item).map((row) => row.name).join(" / ") || (item.example ? t("example_library") : t("invalid_library"));
      const serverText = [...new Set(itemLibraries(item).map((row) => row.server_name))].join(" / ") || "—";
      const latest = (item.member_ids || [item.id]).map((id) => runs.find((run) => run.instance_id === id && !['preview','visibility'].includes(run.kind))).filter(Boolean);
      const durationNotes = (item.member_ids || [item.id]).map((id) => {
        const finished = runs.find((run) => run.instance_id === id && run.finished_at && !['preview','visibility'].includes(run.kind));
        const duration = runDuration(finished);
        if (duration === null) return '';
        const library = (item.member_ids || []).length > 1 ? finished.library_name : '';
        return `<small>${escape([t('last_duration'), library, duration].filter(Boolean).join(' · '))}</small>`;
      }).join('');
      const memberIds = item.count_member_ids || item.member_ids || [item.id];
      const snapshots = memberIds.map((id) => countSnapshots[id]).filter(Boolean);
      const partialCounts = snapshots.length < memberIds.length;
      const sumCount = (key) => snapshots.reduce((total,row) => total+Number(row[key] || 0),0);
      const countText = snapshots.length ? (partialCounts ? '≥' : '')+sumCount('present')+' / '+(partialCounts ? '≥' : '')+sumCount('missing') : t('counts_not_measured');
      const countNote = snapshots.length ? partialCounts ? t('counts_partial') : '' : t('counts_run_hint');
      const supportsArr = !['recent_releases','recently_added','family','continents','myanimelist','anilist','genres','decades','quality','sagas'].includes(item.model) && !(item.model === 'seasonal' && item.seasonal_source === 'local');
      const busy = ['running','queued','stopping'].includes(item.state);
      const canRun = ['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(item.model) && !item.example && !item.local && (item.can_run_manual ?? (!busy && item.enabled));
      const runHint = canRun ? 'run' : ['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(item.model) && !item.enabled ? 'collection_disabled' : busy ? 'busy' : 'engine_unavailable';
      const actions = [["preview", "◉"], ["edit", "✎"], ...(!item.example && !item.local && item.model === "memoria" ? [["people","♙"]] : []), ["duplicate", "⧉"], ["delete", "×"], ...(busy ? [["stop","■"]] : [])];
      const lastExecution = runs.find((run) => (item.running_member_ids || []).includes(run.instance_id) && run.state === 'running') || runs.find((run) => (item.member_ids || [item.id]).includes(run.instance_id));
      const preciseError = item.last_error === 'collections.execution_failed' ? lastExecution?.result?.errors?.find((key) => labels[String(key).replace(/^collections\./,'')]) : null;
      const pendingPublication = latest.flatMap((run) => run.result?.warnings || []).find((key) => ['collections.membership_pending','collections.order_pending'].includes(key));
      const platformNote = item.model === 'platforms' ? latest.some((run) => Number(run.result?.diagnostics?.availability_deferred)>0) ? 'platforms_availability_pending' : latest.some((run) => Number(run.result?.diagnostics?.availability_unknown)>0) ? 'platforms_availability_unknown' : '' : '';
      const originNote = item.model === 'continents' ? latest.some((run) => Number(run.result?.diagnostics?.origin_deferred)>0) ? 'continents_origin_pending' : latest.some((run) => Number(run.result?.diagnostics?.origin_unknown)>0) ? 'continents_origin_unknown' : '' : '';
      const sagasNote = item.model === 'sagas' && item.dry_run !== false ? 'sagas_dry_run_active' : '';
      const qualityNote = item.model === 'quality' && latest.some((run) => (run.result?.warnings || []).includes('collections.quality_inventory_pending')) ? 'quality_inventory_pending' : '';
      const queueGroups = new Map();
      (item.queue_reasons || []).forEach((row) => {
        const key = row.reason+':'+(row.retry_after || '');
        if (!queueGroups.has(key)) queueGroups.set(key,{...row,libraries:[]});
        queueGroups.get(key).libraries.push(row.library_name);
      });
      const queueNote = [...queueGroups.values()].map((row) => [queueGroups.size>1 ? row.libraries.join(', ') : '',t(row.reason.replace(/^collections\./,'')),row.retry_after ? new Date(row.retry_after).toLocaleString() : ''].filter(Boolean).join(' · ')).join(' / ');
      // A warning already listed per library below is not repeated as a general note.
      const syncReasons = new Set((item.sync_issues || []).flatMap((issue) => issue.reasons || []).map((code) => String(code).replace(/^collections\./,'')));
      const unlisted = (key) => key && !syncReasons.has(String(key).replace(/^collections\./,'')) ? key : '';
      const infoNote = unlisted(pendingPublication) || unlisted(originNote) || unlisted(platformNote) || unlisted(qualityNote) || sagasNote;
      const runNote = item.state === 'queued' ? queueNote : ['running','stopping'].includes(item.state) && lastExecution?.result?.stage ? t('phase.'+(item.model === 'continents' && lastExecution.result.stage === 'selection' ? 'classify_countries' : lastExecution.result.stage)) : item.last_error ? t((preciseError || item.last_error).replace(/^collections\./,'')) : infoNote ? t(infoNote.replace(/^collections\./,'')) : '';
      const shortfallNotes = latest.filter((run) => run.result?.diagnostics?.selection_shortfall).map((run) => {
        const {present,limit} = run.result.diagnostics.selection_shortfall;
        const message = t('limit_shortfall').replace('{present}', String(present)).replace('{limit}', String(limit));
        return latest.length > 1 && run.library_name ? run.library_name+' · '+message : message;
      });
      // Shown only while the order/visibility command is waiting, running or failed.
      const presentationNote = item.presentation_state && item.presentation_state !== 'success' ? t('configuration')+' · '+t(item.presentation_state==='pending' ? 'queued' : item.presentation_state) : '';
      const state = item.example ? 'example' : item.local ? 'draft' : busy ? item.state === 'queued' ? item.queue_state || 'waiting' : item.state : item.last_error ? 'error' : item.enabled ? pendingPublication ? 'publication_pending' : item.state === 'idle' ? 'engine_ready' : lastExecution?.kind==='preview' && item.state==='success' ? 'preview_complete' : lastExecution?.result?.outcome==='waiting' ? 'seasonal_waiting' : lastExecution?.result?.outcome==='empty' ? 'completed_empty' : item.state : 'paused';
      const syncNotes = (item.sync_issues || []).map((issue) => {
        const library = libraryFor(issue.library_id)?.name;
        const reasons = issue.reasons.map((code) => code === 'collections.title_collision' && issue.collision_titles?.length ? collisionMessage(issue.collision_titles) : labels[code.replace(/^collections\./, "")]).filter(Boolean);
        const message = reasons.length ? reasons.join(" · ") : t(issue.state || "sync_no_result");
        return `<small>${escape(library ? library + " · " + message : message)}</small>`;
      }).join("");
      // A saved edit or an applied visibility change resets the state to idle; keep the
      // text in line with the dot when the last synchronization still needs a review.
      const displayedState = state === 'running' && lastExecution?.kind === 'preview' ? 'preview_running' : state === 'engine_ready' && item.sync_succeeded === false && !item.local && !item.example && !(item.sync_issues || []).some((issue) => issue.state === 'error') && (item.sync_issues || []).some((issue) => issue.state === 'warning') ? 'warning' : state;
      let syncIndicator = "";
      if (typeof item.sync_succeeded === "boolean" && !item.local && !item.example) {
        // Errors are red; amber is kept for runs that only need a review.
        const failed = state === "error" || (item.sync_issues || []).some((issue) => issue.state === "error");
        const color = item.sync_succeeded ? "text-emerald-400" : failed ? "text-red-400" : "text-amber-400";
        const label = t(item.sync_succeeded ? "sync_succeeded" : failed ? "error" : "sync_needs_review");
        syncIndicator = `<span class="cl-sync-dot ${color}" title="${escape(label)}" aria-hidden="true"></span><span class="sr-only">${escape(label)} · </span>`;
      }
      return `<tr><td><strong>${escape(item.name)}</strong><small>${escape(t("model." + item.model))}</small></td><td>${escape(libraryText)}<small>${escape(serverText)}</small></td><td><span class="cl-badge-mode">${escape(t("mode." + (item.mode === "published" && item.visibility && !Object.values(item.visibility).some(Boolean) ? "private" : item.mode)))}</span>${supportsArr ? `<small>${escape(item.arr_enabled ? t("arr_on") : t("arr_off"))}</small>` : ''}</td><td class="cl-priority">${escape(item.priority ?? 10)}</td><td><span class="cl-state">${syncIndicator}${escape(t(displayedState))}</span>${durationNotes}${runNote ? `<small>${escape(runNote)}</small>` : ''}${presentationNote ? `<small>${escape(presentationNote)}</small>` : ''}${syncNotes}${shortfallNotes.map((note) => `<small>${escape(note)}</small>`).join('')}${latest.filter((run) => run.result?.diagnostics?.providers?.length).map((run) => `<button type="button" class="cl-provider-trigger" data-provider-sources="${escape(run.instance_id)}" data-provider-configuration="${escape(item.id)}" aria-haspopup="dialog" aria-controls="cl-provider-sources">${escape(t('streaming_providers'))}${latest.length > 1 && run.library_name ? ' · '+escape(run.library_name) : ''} <span>(${run.result.diagnostics.providers.length})</span></button>`).join('')}</td><td>${escape(countText)}${countNote ? `<small>${escape(countNote)}</small>` : ''}<small>${escape(!supportsArr ? t('counts_arr_not_applicable') : !item.arr_enabled && item.mode !== 'arr' ? t('arr_off') : snapshots.length && snapshots.every((row) => row.arr_requests != null) ? 'ARR '+(partialCounts ? '≥' : '')+sumCount('arr_requests') : t('counts_arr_not_measured'))}</small></td><td>${item.last_run ? escape(new Date(item.last_run).toLocaleString()) : '—'}<small>${item.next_run ? escape(new Date(item.next_run).toLocaleString()) : '—'}</small></td><td><div class="cl-row-actions">${actions.filter(([action]) => !item.example || action !== "delete").map(([action, glyph]) => `<button type="button" data-action="${action}" data-id="${escape(item.id)}" ${busy && ['duplicate','delete'].includes(action) || action === 'stop' && item.state === 'stopping' ? 'disabled' : ''} title="${escape(t(action))}" aria-label="${escape(t(action) + ' · ' + item.name)}">${glyph}</button>`).join("")}<button type="button" data-action="run" data-id="${escape(item.id)}" ${canRun ? '' : 'disabled'} title="${escape(t(runHint))}" aria-label="${escape(t(runHint))}">▷</button></div>${rowNotices[item.id] && rowNotices[item.id].until > Date.now() ? `<small class="cl-row-notice${rowNotices[item.id].error ? ' is-error' : ''}" role="status">${escape(rowNotices[item.id].text)}</small>` : ''}</td></tr>`;
    }).join("");

  }

  function hasJellyfinLibrary(libraryIds) {
    return libraryIds.some((id) => String(libraryFor(id)?.provider || '').trim().toLowerCase() === 'jellyfin');
  }

  function updateSortAvailability() {
    const ids = [field('library').value];
    if (!field('library_secondary').disabled) ids.push(field('library_secondary').value);
    const jellyfin = hasJellyfinLibrary(ids);
    const arrOnly = field('mode').value === 'arr';
    const nativeOnly = ['genres','decades','quality','sagas'].includes(field('model').value);
    $('#cl-sort-field').hidden = arrOnly || jellyfin || nativeOnly;
    field('sort').disabled = arrOnly || jellyfin || nativeOnly;
    $('#cl-sort-unavailable').hidden = arrOnly || !jellyfin;
    // Keep the source/selection order for existing configs and mixed Plex groups.
    // Hiding an unsupported display control must not change collection membership.
  }

  function updateLibraries(selected, secondary = field('library_secondary').value) {
    const model = modelFor(field('model').value);
    const chartType = model.id === 'tmdb' ? config.tmdb_charts[field('language').value].find((chart) => chart.id === field('tmdb_chart').value)?.media_type : model.id === 'imdb' ? config.imdb_charts[field('language').value].find((chart) => chart.id === field('imdb_chart').value)?.media_type : null;
    const anime = ['myanimelist','anilist'].includes(model.id);
    const animeTypes = anime ? config.anime_charts[field('language').value].find((chart) => chart.id === field(model.id+'_chart').value)?.media_types : null;
    const awardTypes = model.id === 'awards' ? config.awards_options.find((award) => award.id === field('award').value)?.media_types : null;
    const compatible = config.libraries.filter((library) => (String(library.server_status || '').trim().toLowerCase() === 'up' || attachedLibraryIds.has(String(library.id))) && model.media_types.includes(library.media_type) && (!animeTypes || animeTypes.includes(library.media_type)) && (!awardTypes || awardTypes.includes(library.media_type)) && (!chartType || library.media_type === chartType));
    field('library').replaceChildren(new Option(t('select_library'),''), ...compatible.map((library) => new Option(`${library.server_name} / ${library.name}${String(library.server_status || '').trim().toLowerCase() === 'up' ? '' : ' · '+t('server_offline')}`,String(library.id))));
    field('library').value = selected || '';
    field('library').disabled = false;
    const first = libraryFor(field('library').value);
    const others = first && !anime ? compatible.filter((library) => library.media_type !== first.media_type) : [];
    field('library_secondary').replaceChildren(new Option(t('none'),''),...others.map((library) => new Option(`${library.server_name} / ${library.name}${String(library.server_status || '').trim().toLowerCase() === 'up' ? '' : ' · '+t('server_offline')}`,String(library.id))));
    field('library_secondary').value = secondary || '';
    updateArr();
    updateSortAvailability();
  }

  function updateArr(selected) {
    const previous = Object.fromEntries(all('[data-arr-library]').map((node) => [node.dataset.arrLibrary,node.value]));
    const saved = selected && typeof selected === 'object' && !(selected instanceof Event) ? selected : {};
    if (typeof selected === 'number' || typeof selected === 'string') saved[field('library').value] = selected;
    const libraries = [field('library').value,field('library_secondary').value].map(libraryFor).filter(Boolean);
    const container = $('#cl-library-arr-status');
    if (['recent_releases','recently_added','family','continents','myanimelist','anilist','genres','decades','quality','sagas'].includes(field('model').value) || field('model').value === 'seasonal' && field('seasonal_source').value === 'local') {container.replaceChildren();container.hidden = true;return;}
    container.hidden = !libraries.length;
    container.replaceChildren();
    libraries.forEach((library) => {
      const routes = library.arr_routes || [];
      const label = document.createElement('label');
      label.className = 'cl-field';
      label.textContent = `${library.name} · Arr`;
      const select = document.createElement('select');
      select.dataset.arrLibrary = String(library.id);
      select.append(...(routes.length ? routes.map((row) => new Option(row.name,String(row.id))) : [new Option(t('no_arr_link'),'')]));
      const value = saved[library.id] ?? previous[library.id];
      if (routes.some((row) => String(row.id) === String(value))) select.value = String(value);
      select.disabled = !routes.length;
      label.append(select);
      container.append(label);
    });
  }

  // Sagas editor: the server option of the chosen library, read live. The warning
  // is red only when the option is on or cannot be read; a short cache avoids
  // reading the server again on every change.
  const sagasOptionCache = new Map();
  let sagasOptionToken = 0;
  function showSagasOption(state, text, link) {
    const box = $("#cl-sagas-option");
    if (!box) return;
    box.dataset.state = state;
    $("#cl-sagas-option-text").textContent = text;
    $("#cl-sagas-compliance").hidden = !link;
  }
  async function checkSagasOption() {
    const token = ++sagasOptionToken;
    if (field("model").value !== "sagas") return;
    const library = libraryFor(field("library").value);
    if (!library) {showSagasOption("none", t("sagas_option_notice"), true); return;}
    let status = sagasOptionCache.get(String(library.id));
    if (!status || Date.now() - status.at > 30000) {
      showSagasOption("checking", t("sagas_option_checking"), false);
      try {
        const data = await api("/api/collections/sagas/status?library=" + encodeURIComponent(library.id), null, {timeoutMs: 45000});
        const row = (data.libraries || []).find((item) => String(item.library_id) === String(library.id));
        status = {...(row?.status || {state: "unknown"}), at: Date.now()};
        if (status.state !== "unknown") sagasOptionCache.set(String(library.id), status);
      } catch (error) {
        console.error("[vodum] sagas option check failed", error);
        status = {state: "unknown", error: "collections.sagas_status_failed"};
      }
    }
    if (token !== sagasOptionToken) return;
    if (status.state === "off") showSagasOption("off", t("sagas_option_off"), false);
    else if (status.state === "on" && status.setting === "tmdb_box_sets_plugin")
      showSagasOption("on", t("sagas_option_plugin").replace("{name}", status.value || "TMDb Box Sets"), false);
    else if (status.state === "on")
      showSagasOption("on", t("sagas_option_on").replace("{setting}", labels["origin_setting." + status.setting] || status.setting || ""), true);
    else {
      const reason = status.error ? labels[String(status.error).replace(/^collections\./, "")] || "" : "";
      showSagasOption("unknown", [t("sagas_auto_collections_unknown"), reason].filter(Boolean).join(" "), true);
    }
  }

  // Sagas has no publication step: its priority field sits in the first step. A new
  // Sagas configuration starts just after the highest priority of the VODUM collections,
  // so the sagas come after them, like Plex's own collections.
  function placePriorityField(model) {
    const priority = $("#cl-priority-field"), slot = $("#cl-sagas-priority-slot");
    if (!priority || !slot) return;
    if (model.id === "sagas" && priority.parentElement !== slot) slot.append(priority);
    else if (model.id !== "sagas" && priority.parentElement === slot) $("#cl-sort-field").after(priority);
    priority.querySelector("small").textContent = t(model.id === "sagas" ? "sagas_priority_hint" : "priority_hint");
  }
  function highestPriority() {
    const values = drafts.filter((item) => item.model !== "sagas" && !item.example && !item.local)
      .map((item) => Number(item.priority)).filter((value) => Number.isInteger(value) && value >= 1 && value <= 999);
    return values.length ? Math.min(999, Math.max(...values) + 1) : 10;
  }
  function updateModel(reset = false) {
    const model = modelFor(field("model").value);
    if (!model) return;
    placePriorityField(model);
    if (reset && model.id === "sagas" && !editingId) field("priority").value = String(highestPriority());
    $("#cl-library-hint").textContent = t(["seasonal","spotlight","quality","sagas"].includes(model.id) ? "movies_library_only" : "library_hint");
    all("[data-for-model]").forEach((node) => {
      const relevant = node.dataset.forModel.split(",").includes(model.id);
      node.hidden = !relevant;
      const fields = node.matches("input,select") ? [node] : [...node.querySelectorAll("input,select")];
      fields.forEach((input) => {input.disabled = !relevant;});
    });
    if (reset && model.id === "hidden_gems") {field("minimum_rating").value=7.5;field("minimum_votes").value=200;field("maximum_popularity").value=10;}
    if (reset && model.id === "top_country") field("minimum_votes").value=100;
    if (reset) {field("name").value = t("model." + model.id); field("limit").value = model.default_limit;}
    field("frequency").disabled = model.daily;
    if (model.daily) field("frequency").value = "daily";
    $("#cl-daily-note").hidden = !model.daily;
    $("#cl-source-note").textContent = sourceNote(model.id);
    $("#cl-source-note").hidden = !sourceNote(model.id);
    $("#cl-country-label").textContent = t(model.id === "top_country" ? "origin_country" : "country");
    $("#cl-country-hint").textContent = t(model.id === "top_country" ? "top_country_hint" : "country_hint");
    const nativeSorts = {media_list:["release","rank"],myanimelist:["rank"],anilist:["rank"],hidden_gems:["rank"],platforms:["added","release"],continents:["added","release"],genres:["release"],decades:["release"],quality:["release"],sagas:["release"],franchises:["release"],top_country:["rank"],awards:["rank","release","popularity"],family:[field("family_chart").value === "latest" ? "release" : "rank"],tmdb:["rank"],kids:["rank"],recently_added:["added"],imdb:["rank"],memoria:["release","popularity","random"], streaming_country:["rank"], streaming_worldwide:["rank"], seasonal:["daily_random","release","popularity"], recent_releases:["release"], spotlight:["availability"]}[model.id];
    const sorts = [...new Set(["rank","added","random",...nativeSorts])];
    const previousSort = field("sort").value;
    field("sort").replaceChildren(...sorts.map((sort) => new Option(t("sort." + sort), sort)));
    field("sort").value = !reset && sorts.includes(previousSort) ? previousSort : model.id === "family" ? sorts[0] : model.default_sort;
    field('priority').disabled = false;
    field('minimum_votes').min=model.id === 'hidden_gems' ? '1' : '0';
    field('minimum_votes').required=model.id === 'hidden_gems';
    field('all_media').disabled = false;
    if (reset) field('all_media').checked = model.default_limit === 0;

    all('[data-streaming-country]').forEach((option) => {
      option.hidden = !['streaming_country','kids','top_country','platforms'].includes(model.id);
      option.disabled = option.hidden;
    });
    if (!['streaming_country','kids','top_country','platforms'].includes(model.id) && field('country').selectedOptions?.[0]?.hasAttribute('data-streaming-country')) field('country').value = 'FR';
    if (reset) {mediaListPage=0;$("#cl-media-list-search").value="";}
    renderMediaListPicker();
    updateLibraries(field("library").value);
    updateMode();
    updateSchedule();
    updateName();
    updateLimit();
    updatePrerequisites();
    updateSeasonalCalendar();
    if (model.id === 'platforms') refreshPlatformChoices();
    if (['genres','decades'].includes(model.id)) refreshGroupChoices();
    checkSagasOption();
  }

  async function updateSeasonalCalendar() {
    if (field('model').value !== 'seasonal') return;
    const version = ++seasonalCalendarVersion;
    try {
      const data = await api('/api/collections/seasonal/calendar?country='+encodeURIComponent(field('country').value)+'&language='+encodeURIComponent(field('language').value));
      if (version !== seasonalCalendarVersion || field('model').value !== 'seasonal') return;
      seasonalCalendar = data.events;
      data.events.forEach((row) => {
        const input = form.querySelector('[name="events"][value="'+row.id+'"]');
        if (!input) return;
        input.disabled = !row.available;
        if (!row.available) input.checked = false;
        $('[data-seasonal-title="'+row.id+'"]').textContent = row.name;
        $('[data-seasonal-window="'+row.id+'"]').textContent = row.available ? row.date+' · '+t('seasonal_display_window')+' '+row.start+' → '+row.end : t('seasonal_event_unavailable');
      });
      if (step === 3) $('#cl-review').innerHTML = summary(readDraft());
    } catch (error) {
      if (version !== seasonalCalendarVersion) return;
      all('[data-seasonal-window]').forEach((node) => {node.textContent = t('seasonal_calendar_failed');});
      notify(error.message,{error:true});
    }
  }

  let platformChoicesVersion = 0;
  async function refreshPlatformChoices() {
    if (field('model').value !== 'platforms') return;
    const version = ++platformChoicesVersion;
    const country = field('country').value || 'FR';
    const libraries = [field('library').value, field('library_secondary').value].map(libraryFor).filter(Boolean);
    const types = new Set(libraries.map((library) => library.type === 'shows' ? 'tv' : 'movie'));
    const mediaType = types.size > 1 ? 'both' : [...types][0] || 'movie';
    try {
      const data = await api('/api/collections/platform-options?'+new URLSearchParams({country,media_type:mediaType}));
      if (version !== platformChoicesVersion || field('model').value !== 'platforms') return;
      const available = new Map(data.platforms.map((row) => [row.id,row.available]));
      all('[name="platforms"]').forEach((input) => {
        if (input.dataset.wanted === undefined) input.dataset.wanted = input.checked ? '1' : '0';
        input.disabled = !available.get(input.value);
        input.checked = !input.disabled && input.dataset.wanted === '1';
      });
      $('#cl-platform-status').textContent = t('platforms_country_hint');
    } catch (error) {
      if (version === platformChoicesVersion) $('#cl-platform-status').textContent = error.message;
    }
  }

  // Genres and decades come from the cached library snapshots. An empty
  // selection, or every value ticked, means "all": new values join automatically.
  function groupSelection() {
    const inputs = all('[name="group_values"]');
    const checked = inputs.filter((input) => input.checked).map((input) => input.value);
    if (!inputs.length) return groupWanted || [];
    return checked.length === inputs.length ? [] : checked;
  }
  async function refreshGroupChoices() {
    const model = field('model').value;
    if (!['genres','decades'].includes(model)) return;
    const version = ++groupChoicesVersion;
    const container = $('#cl-group-options'), status = $('#cl-group-status');
    if (groupWanted === null) groupWanted = groupSelection();
    const libraries = [field('library').value, field('library_secondary').value].filter(Boolean);
    // Keep the current choices on screen while another library is read.
    if (!libraries.length) {container.replaceChildren(); status.textContent = t('group_library_required'); return;}
    status.textContent = t('group_loading');
    try {
      const params = new URLSearchParams({model,language:field('language').value});
      libraries.forEach((id) => params.append('library',id));
      const data = await api('/api/collections/library-values?'+params);
      if (version !== groupChoicesVersion || field('model').value !== model) return;
      const wanted = new Set(groupWanted);
      container.replaceChildren(...data.choices.map((row) => {
        groupLabels.set(row.key,row.label);
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.type = 'checkbox'; input.name = 'group_values'; input.value = row.key;
        input.checked = !wanted.size || wanted.has(row.key);
        input.addEventListener('change',() => {groupWanted = groupSelection();});
        label.append(input,' '+row.label+' ('+row.count+')');
        return label;
      }));
      status.textContent = t(!data.ready ? 'group_inventory_required' : data.choices.length ? 'group_values_hint' : 'group_values_empty');
    } catch (error) {
      if (version === groupChoicesVersion) status.textContent = error.message;
    }
  }

  function updateSchedule() {
    $('#cl-schedule-field').hidden = field('frequency').value !== 'custom';
    field('schedule').required = field('frequency').value === 'custom';
    const note = $('#cl-schedule-note');
    const frequency = field('frequency').value;
    note.hidden = !['every_6h','every_12h','daily','weekly','monthly'].includes(frequency);
    note.textContent = t(frequency === 'monthly' ? 'monthly_schedule_hint' : ['every_6h','every_12h'].includes(frequency) ? 'hourly_schedule_hint' : 'default_schedule_hint');
  }

  function updateMode() {
    const spotlight = ['spotlight','recent_releases','recently_added','family','continents','myanimelist','anilist','genres','decades','quality','sagas'].includes(field('model').value) || field('model').value === 'seasonal' && field('seasonal_source').value === 'local';
    // Sagas: hundreds of collections, never published to home screens. Its
    // third step lists the server's own collections to keep or delete instead.
    const sagas = field('model').value === 'sagas';
    $('#cl-publication-heading').textContent = t(sagas ? 'origin_title' : spotlight ? 'publication_only' : 'publication_acquisition');
    $('#cl-publication-step-label').textContent = t(sagas ? 'origin_title' : spotlight ? 'publication_only' : 'step_publication');
    $('#cl-publication-content').hidden = sagas;
    $('#cl-sagas-origin').hidden = !sagas;
    $('#cl-review-notice').hidden = sagas;
    const arrMode = form.querySelector('[name=mode][value=arr]');
    arrMode.closest('label').hidden = spotlight; arrMode.disabled = spotlight;
    if (spotlight && arrMode.checked) field('mode').value = 'published';
    $('#cl-acquisition').hidden = spotlight;
    if (spotlight) field('arr_enabled').checked = false;
    const arrOnly = field("mode").value === "arr";
    // Sagas never go to home screens: hundreds of collections.
    $("#cl-visibility").hidden = field("mode").value !== "published" || field("model").value === "sagas";
    // Memoria and sagas use TMDB images, not VODUM artwork.
    $("#cl-poster-style").hidden = arrOnly || ["memoria","sagas"].includes(field("model").value);
    updateSortAvailability();
    $("#cl-priority-field").hidden = arrOnly;
    if (arrOnly) field("arr_enabled").checked = true;
    field("arr_enabled").disabled = arrOnly;
    $("#cl-arr-settings").hidden = !field("arr_enabled").checked;
    $("#cl-memoria-arr").hidden = field("model").value !== "memoria";
    // 6 h / 12 h refreshes are only offered when the collection sends no ARR requests.
    const arrActive = arrOnly || field("arr_enabled").checked;
    for (const value of ["every_6h","every_12h"]) {
      const option = field("frequency").querySelector(`option[value="${value}"]`);
      if (option) option.disabled = arrActive;
    }
    if (arrActive && ["every_6h","every_12h"].includes(field("frequency").value)) field("frequency").value = "daily";
    $("#cl-hourly-note").hidden = !arrActive;
    updateSchedule();
  }

  function readDraft() {
    const model = modelFor(field("model").value);
    return {
      id: editingId || uid(), model: model.id, engine_key: model.engine_key,
      name: field("name").value.trim(), library: field("library").value,
      libraries:[field("library").value, ...(["memoria","streaming_country","streaming_worldwide","recent_releases","recently_added","kids","family","top_country","franchises","continents","platforms","hidden_gems","media_list","genres","decades"].includes(model.id) && field("library_secondary").value ? [field("library_secondary").value] : [])],
      media_list:model.id === 'media_list' ? field('media_list').value : null,
      franchise_lists:model.id === 'franchises' ? all('[name="franchise_lists"]:checked').map((input) => input.value) : [],
      platforms:model.id === "platforms" ? all('[name="platforms"]:checked').filter((input) => !input.disabled).map((input) => input.value) : [],
      genres:model.id === "genres" ? groupSelection() : [],
      decades:model.id === "decades" ? groupSelection() : [],
      qualities:model.id === "quality" ? all('[name="qualities"]:checked').map((input) => input.value) : [],
      ...(model.id === "sagas" ? {min_items:Number(field("min_items").value || 2), dry_run:field("dry_run").checked, replace_origin:field("replace_origin").checked} : {}),
      award:field("award").value || "oscars", award_period:field("award_period").value || "latest",
      family_chart:field("family_chart").value || "top",
      required_audio_language:["family","kids","top_country"].includes(model.id) ? field("required_audio_language").value : "",
      country_chart: field("country_chart").value || "top", minimum_votes:Number(field("minimum_votes").value || (model.id === "hidden_gems" ? 200 : 100)),
      minimum_rating:Number(field("minimum_rating").value), maximum_popularity:Number(field("maximum_popularity").value),
      kids_chart: field("kids_chart").value || "top",
      tmdb_chart: field("tmdb_chart").value || "top_movies",
      anilist_chart: field("anilist_chart")?.value || "tv",
      myanimelist_chart: field("myanimelist_chart")?.value || "tv",
      imdb_chart: field("imdb_chart").value || "top",
      visibility:Object.fromEntries(["home","shared","recommended"].map((key)=>[key,field("mode").value === "published" && field("visibility_"+key).checked])),
      poster_style: document.querySelector('[name="poster_style"]:checked')?.value === "basic" ? "basic" : "ai",
      mode: model.id === "sagas" ? "private" : field("mode").value, language: field("language").value,
      ...(model.id === "sagas" && originPlanShown() ? {origin_keep:[...originChoices.keep], origin_remove:[...originChoices.remove]} : {}),
      content_language: ["streaming_country","streaming_worldwide","kids","awards","top_country"].includes(model.id) ? field("content_language").value : "",
      region: field("region").value || "worldwide",
      country: ["streaming_country", "recent_releases", "seasonal", "kids", "top_country", "platforms"].includes(model.id) ? field("country").value : null,
      frequency: field("frequency").value, limit: field("all_media").checked ? 0 : Number(field("limit").value),
      sort: field("sort").value, priority: Number(field("priority").value),
      arr_enabled: field("arr_enabled").checked, arr_servers: Object.fromEntries(all("[data-arr-library]").map((node) => [node.dataset.arrLibrary,node.value])),
      retention: model.id === "spotlight" ? Number(field("spotlight_retention").value) : Number(field("retention").value),
      min_score:Number(field("min_score").value),release_window_days:Number(field("release_window_days").value),audio_language:field("audio_language").value,
      credits: model.id === "memoria" ? field("credits").value : null,
      max_people:Number(field("max_people").value), min_popularity:Number(field("min_popularity").value),
      seasonal_source: model.id === "seasonal" ? field("seasonal_source").value : null,
      events: model.id === "seasonal" ? all('[name="events"]:checked').map((input) => input.value) : [],
      period: null,
      state: "draft", updated_at: new Date().toISOString(),
      enabled: ['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(model.id) && field('enabled').checked,
      schedule: field('schedule').value.trim(),
    };
  }

  const stepNumber = (value) => value - startStep + 1;
  function showStep(next) {
    step = next;
    all("[data-step]").forEach((node) => {node.hidden = Number(node.dataset.step) !== step;});
    all("[data-step-indicator]").forEach((node) => {
      node.hidden = Number(node.dataset.stepIndicator) < startStep;
      node.querySelector("span").textContent = stepNumber(Number(node.dataset.stepIndicator));
      if (Number(node.dataset.stepIndicator) === step) node.setAttribute("aria-current", "step");
      else node.removeAttribute("aria-current");
    });
    $("#cl-back").disabled = step === startStep;
    $("#cl-next").hidden = step === 3;
    $("#cl-save").hidden = step !== 3;
    $("#cl-step-label").textContent = `${t("step")} ${stepNumber(step)} ${t("of")} ${stepNumber(3)}`;
    if (step === 3) $("#cl-review").innerHTML = summary(readDraft());
    editor.scrollTop = 0;
    if (editor.open) $("[data-step='" + step + "']").querySelector("input:not(:disabled),select:not(:disabled)")?.focus();
  }

  function validStep() {
    if (step === 0) return Boolean(modelFor(field("model").value));
    if (step === 1 && field('model').value === 'media_list' && !(config.franchise_lists || []).some((row) => row.id===field('media_list').value && row.enabled)) {notify(t('media_list_required'));$('#cl-media-list-search').focus();return false;}
    if (step === 1 && field("model").value === "seasonal") {
      const first = form.querySelector('[name="events"]');
      first.setCustomValidity(all('[name="events"]:checked').length ? "" : t("name_required"));
    }
    const controls = [...$("[data-step='" + step + "']").querySelectorAll("input,select")];
    for (const input of controls) {if (!input.disabled && !input.reportValidity()) return false;}
    if (step === 1 && !field("name").value.trim()) {field("name").focus(); notify(t("name_required")); return false;}
    return true;
  }

  function openEditor(model = "memoria", item = null, duplicate = false, chooseModel = false) {
    form.reset();
    attachedLibraryIds = new Set(item && !duplicate ? (item.libraries || [item.library]).map(String) : []);
    $("#cl-library-arr-status").replaceChildren();
    all('[name="events"],[name="franchise_lists"]').forEach((input) => input.setCustomValidity(""));
    editingId = item && !duplicate && !item.example && !item.local ? item.id : null;
    duplicateSource = duplicate && item && !item.example && !item.local ? item.id : null;
    duplicateLibrary = duplicate && item ? item.library : null;
    field("model").value = model;
    franchiseLinkedIds=Array.isArray(item?.franchise_lists) ? [...item.franchise_lists] : (config.franchise_lists || []).filter((row) => row.is_vodum).map((row) => row.id);
    renderFranchiseLists();
    all('[name="platforms"]').forEach((input) => {input.checked=true;input.dataset.wanted="1";});
    groupWanted = [];
    updateModel(true);
    if (item) {
      for (const key of ["media_list","name","language","region","country","content_language","imdb_chart","myanimelist_chart","anilist_chart","tmdb_chart","kids_chart","family_chart","country_chart","minimum_votes","minimum_rating","maximum_popularity","award","award_period","required_audio_language","frequency","limit","sort","priority","retention","credits","mode","min_score","release_window_days","audio_language","schedule","max_people","min_popularity","seasonal_source"]) {
        if (item[key] !== undefined && item[key] !== null) field(key).value = String(item[key]);
      }
      if (model === 'spotlight') field('spotlight_retention').value = item.retention || 30;
      if (duplicate && model !== 'memoria') field("name").value = item.name + " · " + t("copy");
      field('all_media').checked = Number(item.limit) === 0;
      if (field('all_media').checked) field('limit').value = '30';
      field("arr_enabled").checked = Boolean(item.arr_enabled);
      field('enabled').checked = Boolean(item.enabled) && !duplicate;
      for (const key of ['home','shared','recommended']) field('visibility_'+key).checked = item.visibility?.[key] ?? item.mode === 'published';
      all('[name="poster_style"]').forEach((input) => {input.checked = input.value === (item.poster_style === 'basic' ? 'basic' : 'ai');});
      if (model === 'sagas') {field('min_items').value = String(item.min_items ?? 2); field('dry_run').checked = item.dry_run !== false; field('replace_origin').checked = item.replace_origin !== false;}
      if (model === 'quality') all('[name="qualities"]').forEach((input) => {input.checked=(item.qualities?.length ? item.qualities : ['4k','1080','720','sd']).includes(input.value);});
      if (['genres','decades'].includes(model)) {groupWanted = (item[model] || []).map(String); refreshGroupChoices();}
      if (model === 'platforms') all('[name="platforms"]').forEach((input) => {input.checked=(item.platforms || Object.keys(config.platform_options)).includes(input.value);input.dataset.wanted=input.checked ? '1' : '0';});
      all('[name="franchise_lists"]').forEach((input) => {input.checked = !Array.isArray(item.franchise_lists) || item.franchise_lists.includes(input.value);});
      updateFranchiseCounts();
      all('[name="events"]').forEach((input) => {input.checked = (item.events || []).includes(input.value);});
      updateModel();
      updateLibraries(duplicate ? "" : (item.libraries || [item.library])[0],duplicate ? "" : (item.libraries || [])[1]);
      updateArr(duplicate ? {} : (item.arr_servers || item.arr_server));
    }
    updateName(); updateLimit();
    startStep = chooseModel ? 0 : 1;
    $("#cl-editor-title").textContent = chooseModel ? t("new") : t("model." + model);
    showStep(startStep);
    updateEditorLock();
    checkSagasOption();
    loadOriginPlan(model === 'sagas' ? editingId : null);
    editor.showModal();
  }

  root.addEventListener('vodum:lists-updated', (event) => {
    config.franchise_lists = event.detail;
    renderMediaListPicker();
    if (field("model").value === "media_list") updateName();
    renderFranchiseLists();
  });
  root.addEventListener('vodum:list-links-updated',(event) => {
    drafts=event.detail.instances;
    config.franchise_lists=event.detail.definitions;
    renderRows();
    renderMediaListPicker();
  });
  root.addEventListener('vodum:list-usage', (event) => {
    const item = drafts.find((row) => row.id === event.detail || (row.member_ids || []).includes(event.detail));
    if (item) openEditor(item.model,item);
  });
  document.querySelectorAll("[data-create]").forEach((button) => button.addEventListener("click", () => openEditor("memoria", null, false, true)));
  all("[data-configure]").forEach((card) => {
    card.addEventListener("click", () => openEditor(card.dataset.configure));
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {event.preventDefault(); openEditor(card.dataset.configure);}
    });
  });
  all('[name="model"]').forEach((input) => input.addEventListener("change", () => updateModel(true)));
  all('[name="mode"]').forEach((input) => input.addEventListener("change", updateMode));
  field("arr_enabled").addEventListener("change", updateMode);
  field('frequency').addEventListener('change',updateSchedule);
  field("award").addEventListener("change",() => {updateName();updateLibraries(field("library").value);});
  field("award_period").addEventListener("change",updateName);
  field("family_chart").addEventListener("change",() => updateModel());
  field("kids_chart").addEventListener("change",updateName);
  field("country_chart").addEventListener("change",updateName);
  for (const provider of ['myanimelist','anilist']) {
    field(provider+'_chart')?.addEventListener("change",() => {updateLibraries(field("library").value);updateName();});
  }
  field("library").addEventListener("change",() => {if (['myanimelist','anilist'].includes(field("model").value)) updateName();});
  field("imdb_chart").addEventListener("change",() => {updateName();updateLibraries(field("library").value);});
  field("tmdb_chart").addEventListener("change",() => {updateName();updateLibraries(field("library").value);});
  field("library").addEventListener("change", () => updateLibraries(field("library").value));
  field("library").addEventListener("change", () => {checkSagasOption(); renderOriginPlan();});
  // The Compliance link opens the setting on the server of the chosen library, or on every server.
  $("#cl-sagas-compliance")?.addEventListener("click", (event) => {
    const link = event.currentTarget;
    const library = libraryFor(field("library").value);
    const params = new URLSearchParams({show: "everything"});
    if (library) {
      params.set("provider", library.provider);
      params.append("servers", library.server_id);
      params.set("q", library.provider === "jellyfin" ? "AutomaticallyAddToCollection" : "autoCollectionThreshold");
    } else params.set("q", "collection");
    link.href = `${link.dataset.base}?${params}`;
  });
  // A new collection takes the display language of the library chosen for it.
  field("library").addEventListener("change", () => {
    if (editingId) return;
    const language = libraryFor(field("library").value)?.display_language;
    const select = field("language");
    if (!language || !select || select.value === language || ![...select.options].some((option) => option.value === language)) return;
    select.value = language;
    select.dispatchEvent(new Event("change"));
  });
  field("library_secondary").addEventListener("change",() => {updateArr();updateSortAvailability();});
  all('[name="platforms"]').forEach((input) => input.addEventListener('change',() => {input.dataset.wanted=input.checked ? '1' : '0';}));
  for (const name of ['country','library','library_secondary']) field(name).addEventListener('change',refreshPlatformChoices);
  for (const name of ['language','library','library_secondary']) field(name).addEventListener('change',refreshGroupChoices);
  field("language").addEventListener("change",() => {updateName();updateSeasonalCalendar();});
  field("content_language").addEventListener("change",updateName);
  field("region").addEventListener("change",updateName);
  field("country").addEventListener("change",() => {updateName();updateSeasonalCalendar();});
  field("name").addEventListener("change",() => {if (field("model").value === "streaming_country") updateName();});
  field("seasonal_source").addEventListener("change",() => {updateMode();updateArr();updatePrerequisites();});
  field("all_media").addEventListener("change",updateLimit);
  all('[name="events"]').forEach((input) => input.addEventListener("change", () => form.querySelector('[name="events"]').setCustomValidity("")));
  $("#cl-next").addEventListener("click", () => {if (validStep()) showStep(Math.min(step + 1, 3));});
  $("#cl-back").addEventListener("click", () => showStep(Math.max(step - 1, startStep)));
  $("[data-close]").addEventListener("click", () => editor.close());
  sourcesDialog.querySelector('[data-close-sources]').addEventListener('click', () => sourcesDialog.close());
  root.addEventListener('click', (event) => {
    const button = event.target.closest('[data-provider-sources]');
    if (!button) return;
    const run = runs.find((row) => String(row.instance_id) === button.dataset.providerSources && !['preview','visibility'].includes(row.kind));
    const item = drafts.find((row) => String(row.id) === button.dataset.providerConfiguration);
    if (!run || !item) return;
    $('#cl-provider-context').textContent = [item.name,run.library_name].filter(Boolean).join(' · ');
    const result = run.result || {};
    const shortfall = result.diagnostics?.selection_shortfall;
    const missing = shortfall?.missing_candidates || [];
    const missingList = missing.length ? `<section><h3>${escape(t('missing_to_fill'))} (${missing.length})</h3><ol>${missing.map(({title,year,arr_status}) => `<li>${escape(title)}${year ? ' ('+escape(year)+')' : ''}${arr_status ? ' · '+escape(t('arr_status.'+arr_status)) : ''}</li>`).join('')}</ol></section>` : '';
    const missingNote = shortfall && !missing.length ? `<p class="cl-muted">${escape(t(Array.isArray(shortfall.missing_candidates) ? 'missing_none_verified' : 'missing_run_again'))}</p>` : '';
    $('#cl-provider-content').innerHTML = streamingDetails(result) + missingList + missingNote;
    if (!sourcesDialog.open) sourcesDialog.showModal();
  });
  $("[data-close-preview]").addEventListener("click", () => preview.close());
  $("#cl-examples").addEventListener("click", () => {examplesVisible = !examplesVisible; renderRows();});
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if ($('#cl-save').disabled) return;
    if (step !== 3) {if (validStep()) showStep(step + 1); return;}
    const draft = readDraft();
    if (!libraryFor(draft.library)) {showStep(1); notify(t("invalid_library")); return;}
    saveBusy = true;
    $('#cl-save').disabled = true;
    $('#cl-save').textContent = t('saving');
    try {
      const path = duplicateSource ? '/api/collections/'+encodeURIComponent(duplicateSource)+'/duplicate' : editingId ? '/api/collections/'+encodeURIComponent(editingId)+'/save' : '/api/collections';
      const data = await api(path,draft);
      pendingSave = null;
      drafts = [...drafts.filter((item) => item.id !== data.instance.id),data.instance];
      renderRows();
      editor.close(); tab('instances');
      const refreshed = await refresh({reportError:false});
      const warnings = (data.warnings || []).map((key) => t(key.replace(/^collections\./,'')));
      if (refreshed === false) warnings.push(t('saved_refresh_pending'));
      notify([t('saved_server'),...warnings].join(' '),{persistent:true,focus:true});
    } catch (error) {
      console.error('[vodum] saving collection failed',error);
      pendingSave = {draft,editingId,duplicateSource};
      editor.close();
      notify(t(error.rejected ? 'save_rejected' : 'save_failed') + ' ' + error.message,{error:true,persistent:true,configure:['tmdb_key_required','myanimelist_key_required'].includes(error.code),focus:true});
    }
    finally {saveBusy = false;updateEditorLock();$('#cl-save').textContent = t('save_draft');}
  });
  $('#cl-feedback-dismiss').addEventListener('click',() => {$('#cl-feedback').hidden = true;});
  // The keys are set in the External services modal (templates/partials/external_services_modal.html).
  const openExternalServices = (focus) => window.vodumExternalServices?.open({focus});
  $('#cl-editor-key-settings').addEventListener('click',() => {
    const focus = field('model').value === 'myanimelist' ? 'myanimelist' : 'tmdb';
    editor.close();
    openExternalServices(focus);
  });
  $('#cl-feedback-settings').addEventListener('click',() => {openExternalServices(pendingSave?.draft?.model === 'myanimelist' ? 'myanimelist' : 'tmdb');});
  document.addEventListener('vodum:external-services-changed',(event) => {
    const services = event.detail?.services || {};
    sharedSettings = {...sharedSettings, has_tmdb_key:Boolean(services.tmdb?.configured), has_myanimelist_key:Boolean(services.myanimelist?.configured), legacy_key_conflict:Boolean(event.detail?.legacy_key_conflict)};
    updatePrerequisites();
  });
  $('#cl-feedback-resume').addEventListener('click',() => {
    if (!pendingSave) return;
    const saved = pendingSave;
    $('#cl-feedback').hidden = true;
    openEditor(saved.draft.model,{...saved.draft,local:true});
    editingId = saved.editingId;
    duplicateSource = saved.duplicateSource;
    showStep(3);
    updateEditorLock();
  });
  function confirmCollectionDelete(item) {
    if (deleteDialog.open) return Promise.resolve(false);
    $('#cl-delete-name').textContent = item.name;
    $('#cl-delete-description').textContent = t(item.local ? 'confirm_delete' : 'delete_server_confirm');
    deleteDialog.returnValue = 'cancel';
    return new Promise((resolve) => {
      deleteDialog.addEventListener('close', () => resolve(deleteDialog.returnValue === 'delete'), {once:true});
      deleteDialog.showModal();
      $('#cl-delete-cancel').focus();
    });
  }

  $("#cl-rows").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const item = [...drafts, ...examples()].find((candidate) => candidate.id === button.dataset.id);
    if (!item) return;
    if (button.dataset.action === 'stop') {
      button.disabled = true;
      try {await stopInstance(item.id);} catch (error) {notify(error.message,{error:true});button.disabled=false;}
      return;
    }
    if (button.dataset.action === 'people') {await openPeople(item);return;}
    const backend = !item.example && !item.local;
    if (button.dataset.action === "preview" && (!backend || !['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(item.model))) {$("#cl-preview-content").innerHTML = summary(item); preview.showModal();}
    if (button.dataset.action === "edit") openEditor(item.model, item);
    if (button.dataset.action === "duplicate") openEditor(item.model, item, true);
    let kind;
    if (button.dataset.action === 'run') kind = 'sync';
    if (button.dataset.action === 'preview' && backend && ['memoria','spotlight','streaming_country','streaming_worldwide','recent_releases','seasonal','imdb','myanimelist','anilist','recently_added','kids','tmdb','family','awards','top_country','franchises','continents','platforms','hidden_gems','media_list','genres','decades','quality','sagas'].includes(item.model)) kind = 'preview';
    if (button.dataset.action === 'delete' && !item.example) {
      if (!await confirmCollectionDelete(item)) return;
      if (backend) kind = 'delete';
      else if (item.local) {
        localDrafts = localDrafts.filter((draft) => draft.id !== item.id);
        window.localStorage.setItem(storageKey,JSON.stringify(localDrafts));
        await refresh();
      }
    }
    // A preview already done (or running) is shown, not run again: History has a
    // button to run it again.
    if (kind === 'preview' && (previews.some((row) => String(row.group_id) === String(item.id)) || activeCollectionStates.has(item.state))) {showPreview(item.id);return;}
    if (kind) {
      button.disabled = true;
      try {await api('/api/collections/'+encodeURIComponent(item.id)+'/run',{kind});notify(t('run_queued'));rowNotices[item.id] = {text:t('run_queued'),until:Date.now()+15000};if (kind === 'preview') showPreview(item.id);await refresh();}
      catch (error) {if (!error.rejected) console.error('[vodum] queue collection failed',error);notify(error.message,{error:true,persistent:true});rowNotices[item.id] = {text:error.message,error:true,until:Date.now()+15000};renderRows();button.disabled = false;}
    }
  });
  $('#cl-editor-stop').addEventListener('click',async () => {
    if (!editingId) return;
    $('#cl-editor-stop').disabled = true;
    try {await stopInstance(editingId);} catch (error) {notify(error.message,{error:true});}
    finally {$('#cl-editor-stop').disabled = false;}
  });
  function peopleMessage(message) {
    $('#cl-people-message').textContent = message;
    $('#cl-people-message').hidden = !message;
  }
  const personRow = (person,removable = true) => `<article class="cl-person-row">${portrait(person)}<div class="cl-person-info"><div class="cl-person-title"><strong>${escape(person.name)}</strong><span class="cl-person-score">${escape(t('popularity_score'))}: ${escape(person.popularity_score ?? t('score_unknown'))}</span></div><small>${escape(t(person.manual ? 'person_manual' : 'person_auto'))} · ${escape(t('person_state.'+person.status))} · TMDb ${escape(person.tmdb_id)}${person.death_date ? ' · '+escape(person.death_date) : ''}${person.expires_at ? ' · '+escape(t('expires_at'))+' '+escape(new Date(person.expires_at).toLocaleDateString()) : ''}</small></div><div class="cl-person-actions">${person.status!=='published' ? `<button type="button" class="cl-button ${!person.manual ? 'cl-button-primary' : ''}" data-person-action="add" data-person-id="${person.tmdb_id}" ${peopleEditable ? '' : 'disabled'}>${escape(t('validate_person'))}</button>` : ''}${removable && person.status!=='excluded' ? `<button type="button" class="cl-button" data-person-action="exclude" data-person-id="${person.tmdb_id}" ${peopleEditable ? '' : 'disabled'}>${escape(t('exclude_person'))}</button>` : ''}</div></article>`;
  function renderPeople(data) {
    peopleEditable = data.editable;
    $('#cl-people-busy').hidden = data.editable;
    $('#cl-people-list').innerHTML = `<p class="cl-muted">${escape(t('people_limit'))}: ${escape(data.max_people)} · ${escape(t('min_popularity'))}: ${escape(data.min_popularity)}</p>` + (data.people.length ? data.people.map((person) => personRow(person)).join('') : `<p class="cl-empty">${escape(t('people_empty'))}</p>`)
      + ((data.filtered_people || []).length ? `<h3>${escape(t('filtered_people'))}</h3>` + data.filtered_people.map((person) => personRow(person,false)).join('') : '');
    all('#cl-people-results button[data-person-action]').forEach((button) => {button.disabled = !data.editable;});
  }
  async function refreshPeople() {
    const id = peopleInstance, version = peopleVersion;
    if (!id) return;
    try {
      const data = await api('/api/collections/'+encodeURIComponent(id)+'/people');
      if (id === peopleInstance && version === peopleVersion) renderPeople(data);
    } catch (error) {if (id === peopleInstance) peopleMessage(error.message);}
  }
  async function openPeople(item) {
    peopleInstance = item.id; peopleVersion++;
    peopleMessage('');
    $('#cl-people-results').replaceChildren();
    $('#cl-person-search').reset();
    $('#cl-people-list').textContent = t('searching');
    peopleDialog.showModal();
    await refreshPeople();
  }
  $('#cl-people-close').addEventListener('click',() => peopleDialog.close());
  peopleDialog.addEventListener('close',() => {peopleInstance = null;peopleVersion++;});
  $('#cl-person-search').addEventListener('submit',async (event) => {
    event.preventDefault();
    const id = peopleInstance, version = ++peopleVersion;
    const query = event.currentTarget.elements.namedItem('query').value.trim();
    const button = event.currentTarget.querySelector('button');
    button.disabled = true;peopleMessage(t('searching'));
    try {
      const data = await api('/api/collections/'+encodeURIComponent(id)+'/people/search',{query});
      if (id !== peopleInstance || version !== peopleVersion) return;
      peopleMessage('');
      $('#cl-people-results').innerHTML = data.people.length ? data.people.map((person) => `<article class="cl-person-row">${portrait(person)}<div class="cl-person-info"><strong>${escape(person.name)}</strong><small>TMDb ${escape(person.tmdb_id)} · ${escape(person.known_for || person.department)}</small></div><button type="button" class="cl-button" data-person-action="add" data-person-id="${person.tmdb_id}" ${peopleEditable ? '' : 'disabled'}>${escape(t('add_person'))}</button></article>`).join('') : `<p class="cl-muted">${escape(t('no_results'))}</p>`;
    } catch (error) {if (id === peopleInstance) peopleMessage(error.message);}
    finally {button.disabled = false;}
  });
  peopleDialog.addEventListener('click',async (event) => {
    const button = event.target.closest('[data-person-action]');
    if (!button || !peopleInstance) return;
    const id = peopleInstance;button.disabled = true;
    try {
      const data = await api('/api/collections/'+encodeURIComponent(id)+'/people',{action:button.dataset.personAction,tmdb_id:Number(button.dataset.personId)});
      if (id !== peopleInstance) return;
      renderPeople(data);
      peopleMessage([t('people_changed'),...(data.warnings || []).map((key) => t(key.replace(/^collections\./,'')))].join(' '));
      await refresh();
    } catch (error) {if (id === peopleInstance) peopleMessage(error.message);}
    finally {if (button.isConnected) button.disabled = !peopleEditable;}
  });
  $('#cl-inventory-refresh').addEventListener('click',async () => {
    try {await api('/api/collections/inventory/refresh',{});notify(t('run_queued'));await refresh();}
    catch(error) {notify(error.message,{error:true});}
  });
  const concealSecrets = all('[data-secret-url]').map((button) => {
    const input = document.getElementById(button.getAttribute('aria-controls'));
    let visibilityRequest = 0;
    const hide = () => {
      visibilityRequest++;
      if (input.readOnly) input.value = '';
      input.readOnly = false;
      input.type = 'password';
      button.setAttribute('aria-pressed','false');
    };
    button.addEventListener('click', async () => {
      if (input.type === 'text') {
        hide();
        return;
      }
      if (!input.value) {
        const request = ++visibilityRequest;
        button.disabled = true;
        try {
          const data = await api(button.dataset.secretUrl, {}, {readOnly:true});
          if (request !== visibilityRequest) return;
          if (!input.value && data.value) {
            input.value = data.value;
            input.readOnly = true;
          }
        } catch (error) {
          if (request === visibilityRequest) notify(error.message,{error:true});
          return;
        } finally {
          button.disabled = false;
        }
      }
      input.type = 'text';
      button.setAttribute('aria-pressed','true');
    });
    return hide;
  });
  function hideCollectionSecrets() {
    concealSecrets.forEach((hide) => hide());
  }
  window.addEventListener('pagehide', hideCollectionSecrets);
  document.addEventListener('visibilitychange', () => {if (document.hidden) hideCollectionSecrets();});
  // The only shared setting left is a checkbox: it is saved as soon as it changes, and put back if the save fails.
  $('#cl-settings-form').addEventListener('submit',(event) => event.preventDefault());
  $('#cl-settings-form [name=suppress_empty]').addEventListener('change',async (event) => {
    const box = event.currentTarget;
    settingsDirty = true;
    box.disabled = true;
    try {
      const data = await api('/api/collections/settings',{suppress_empty:box.checked});
      settingsDirty = false; renderSettings(data.settings); notify(t('settings_saved'));
    } catch (error) {
      console.error('[vodum] shared collection settings failed',error);
      box.checked = !box.checked; settingsDirty = false;
      notify(error.message,{error:true,persistent:true});
    } finally {box.disabled = false;}
  });
  renderSettings(config.settings);
  // Origin collections: what Plex and Jellyfin create on their own. In the
  // Sagas configuration, the step after the criteria lists them from the last
  // analysis; the admin's choices are saved with the configuration.
  let originPlan = null, originFilter = 'duplicates', originRequest = 0;
  const originChoices = {keep:new Set(), remove:new Set()};
  async function loadOriginPlan(id) {
    const request = ++originRequest;
    originPlan = null;
    originChoices.keep = new Set(); originChoices.remove = new Set();
    renderOriginPlan();
    if (!id) return;
    try {
      const data = await api('/api/collections/'+encodeURIComponent(id)+'/sagas-plan');
      if (request !== originRequest) return;
      originPlan = data.plan;
      originChoices.keep = new Set((data.choices?.keep || []).map(String));
      originChoices.remove = new Set((data.choices?.remove || []).map(String));
      renderOriginPlan();
    } catch (error) {if (request === originRequest) notify(error.message,{error:true});}
  }
  // The analysis belongs to one library: another library has none yet.
  const originPlanShown = () => originPlan && String(originPlan.library_id) === String(field('library').value) ? originPlan : null;
  const replacedByDefault = (row) => row.reason === 'replaced';
  const protectedOrigin = (row) => ['smart','other_libraries'].includes(row.reason);
  function originDeletes(row) {
    if (protectedOrigin(row)) return false;
    return replacedByDefault(row) ? !originChoices.keep.has(String(row.id)) : originChoices.remove.has(String(row.id));
  }
  function originItem(row) {
    const checked = originDeletes(row);
    const count = row.count === 1 ? t('origin_film') : t('origin_films').replace('{count}',String(row.count));
    return `<label class="cl-origin-item${checked ? ' is-deleted' : ''}"><input type="checkbox" data-origin-id="${escape(row.id)}" ${checked ? 'checked' : ''} ${protectedOrigin(row) ? 'disabled' : ''}><span><strong>${escape(row.title)}</strong><small>${escape(count)} · ${escape(t(checked ? 'origin_action.delete' : 'origin_action.keep'))} · ${escape(t('origin_reason.'+(replacedByDefault(row) ? (checked ? 'replaced' : 'admin_kept') : checked ? 'admin_choice' : row.reason)))}</small></span></label>`;
  }
  function renderOriginPlan() {
    const plan = originPlanShown();
    $('#cl-sagas-origin .cl-origin-filters').hidden = !plan;
    if (!plan) {
      $('#cl-origin-plan-meta').textContent = t('origin_no_plan');
      $('#cl-origin-stats').innerHTML = '';$('#cl-origin-rows').innerHTML = '';$('#cl-origin-selection').textContent = '';
      $('#cl-origin-plan-notice').hidden = true;
      return;
    }
    const kind = plan.preview ? 'origin_plan_preview' : plan.dry_run ? 'origin_plan_dry_run' : 'origin_plan_real';
    $('#cl-origin-plan-meta').textContent = t('origin_plan_meta').replace('{date}',new Date(plan.updated_at).toLocaleString()).replace('{kind}',t(kind))+(plan.complete ? '' : ' · '+t('origin_plan_partial'));
    const blocked = plan.auto_collections && plan.auto_collections.state !== 'off';
    const notice = $('#cl-origin-plan-notice');
    notice.hidden = !blocked;
    notice.textContent = blocked ? t(plan.auto_collections.state === 'on' ? 'sagas_auto_collections_on' : 'sagas_auto_collections_unknown') : '';
    const counts = plan.counts || {};
    $('#cl-origin-stats').innerHTML = ['origin','duplicates','sagas','delete','keep'].map((key) => `<div><strong>${escape(counts[key] ?? 0)}</strong><span>${escape(t('origin_stat.'+key))}</span></div>`).join('');
    const sagas = plan.sagas || [], others = plan.others || [];
    const groups = {duplicates:sagas.filter((saga) => saga.origin.length > 1), replaced:sagas.filter((saga) => saga.origin.length), kept:[], all:sagas};
    all('[data-origin-filter]').forEach((button) => {
      const key = button.dataset.originFilter;
      button.setAttribute('aria-pressed',String(key === originFilter));
      button.querySelector('span').textContent = ' ('+(key === 'kept' ? others.length : key === 'all' ? sagas.length+others.length : groups[key].length)+')';
    });
    const sagaCards = (originFilter === 'kept' ? [] : groups[originFilter]).map((saga) => {
      const deleted = saga.origin.filter(originDeletes).length;
      const films = saga.count === 1 ? t('origin_film') : t('origin_films').replace('{count}',String(saga.count));
      return `<article class="cl-origin-saga"><header><strong>${escape(saga.title)}</strong><small>TMDb · ${escape(films)}</small><span class="cl-origin-spacer"></span>${deleted ? `<span class="cl-origin-pill is-delete">${escape(t('origin_deleted_count').replace('{count}',String(deleted)))}</span>` : ''}<span class="cl-origin-pill is-create">${escape(t('origin_created'))}</span></header><div class="cl-origin-columns"><div><h5>${escape(t('origin_today'))}</h5>${saga.origin.map(originItem).join('') || `<p class="cl-muted">${escape(t('origin_none_after'))}</p>`}</div><div class="cl-origin-arrow" aria-hidden="true">→</div><div><h5>${escape(t('origin_after'))}</h5><p class="cl-origin-new"><strong>${escape(saga.title)}</strong> <span class="cl-origin-pill is-create">VODUM</span></p><small>${escape((saga.films || []).join(' · '))}</small></div></div></article>`;
    }).join('');
    const otherCards = ['kept','all'].includes(originFilter) && others.length ? `<article class="cl-origin-saga"><header><strong>${escape(t('origin_others_title'))}</strong></header><div class="cl-origin-others">${others.map(originItem).join('')}</div></article>` : '';
    $('#cl-origin-rows').innerHTML = sagaCards + otherCards || `<p class="cl-muted">${escape(t('no_results'))}</p>`;
    updateOriginSelection();
  }
  function updateOriginSelection() {
    const plan = originPlanShown();
    if (!plan) return;
    const rows = [...(plan.sagas || []).flatMap((saga) => saga.origin), ...(plan.others || [])];
    $('#cl-origin-selection').textContent = t('origin_selection').replace('{delete}',String(rows.filter(originDeletes).length)).replace('{create}',String((plan.sagas || []).length));
  }
  $('#cl-sagas-origin').addEventListener('click',(event) => {
    const button = event.target.closest('[data-origin-filter]');
    if (!button) return;
    originFilter = button.dataset.originFilter;
    renderOriginPlan();
  });
  $('#cl-origin-rows').addEventListener('change',(event) => {
    const input = event.target.closest('[data-origin-id]');
    const plan = originPlanShown();
    if (!input || !plan) return;
    const id = input.dataset.originId;
    const row = [...(plan.sagas || []).flatMap((saga) => saga.origin), ...(plan.others || [])].find((entry) => String(entry.id) === id);
    if (!row) return;
    if (replacedByDefault(row)) {if (input.checked) originChoices.keep.delete(id); else originChoices.keep.add(id);}
    else if (input.checked) originChoices.remove.add(id); else originChoices.remove.delete(id);
    renderOriginPlan();
  });

  renderRows();
  refresh();
  window.setInterval(() => refresh({reportError:false,background:true}),2000);
  document.addEventListener('visibilitychange',() => {if (!document.hidden) refresh();});
})();
