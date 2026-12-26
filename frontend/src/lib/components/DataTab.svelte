<script lang="ts">
	import {
		Database,
		Download,
		RefreshCw,
		Check,
		CircleAlert,
		X,
		HardDrive,
		FileSpreadsheet,
		Calendar,
		Bot,
		Upload,
		Sparkles,
		Trash2
	} from '@lucide/svelte';
	import { DEFAULT_SYMBOLS, formatDateOnly } from '#lib/utils/formatters.ts';

	let {
		dataSymbol,
		onSymbolChange
	}: {
		dataSymbol: string;
		onSymbolChange: (sym: string) => void;
	} = $props();

	let dataStatus = $state<any>(null);
	let isDataLoading = $state(false);
	let isUploading = $state(false);
	let isDraggingFiles = $state(false);
	let uploadMessage = $state<{ type: 'success' | 'error'; text: string; details?: any } | null>(null);
	let autoExtractIndex = $state(true);
	let uploadDataType = $state<'AUTO' | 'OPTIONS' | 'INDEX'>('AUTO');
	let cleanOverwrite = $state(false);
	let isDeletingFile = $state(false);
	let isPruningMock = $state(false);
	let fileInputElement = $state<HTMLInputElement | null>(null);

	let thetadataStartDate = $state('');
	let thetadataEndDate = $state('');
	let thetadataMock = $state(false);
	let thetadataSyncTarget = $state<'all' | 'index' | 'options'>('all');
	let isThetaSyncing = $state(false);
	let thetadataLog = $state<string | null>(null);
	let isExtractingIndex = $state(false);

	let isDownloadingIndex = $state(false);
	let downloadIndexMessage = $state<{ type: 'success' | 'error'; text: string } | null>(null);

	async function loadDataStatus(sym = dataSymbol) {
		isDataLoading = true;
		try {
			const res = await fetch(`/api/data/status?symbol=${encodeURIComponent(sym)}`);
			if (res.ok) {
				dataStatus = await res.json();
			}
		} catch (e) {
			console.warn('Backend not yet reachable for data status:', e);
		} finally {
			isDataLoading = false;
		}
	}

	$effect(() => {
		const sym = dataSymbol;
		loadDataStatus(sym);
	});

	async function downloadYahooIndex() {
		if (isDownloadingIndex) return;
		isDownloadingIndex = true;
		downloadIndexMessage = null;
		try {
			const res = await fetch(`/api/data/download-index?symbol=${encodeURIComponent(dataSymbol)}&start_date=2010-01-01`, {
				method: 'POST'
			});
			const data = await res.json();
			if (res.ok) {
				downloadIndexMessage = {
					type: 'success',
					text: data.message || `Index ${dataSymbol} erfolgreich aktualisiert!`
				};
				await loadDataStatus(dataSymbol);
				setTimeout(() => (downloadIndexMessage = null), 6000);
			} else {
				downloadIndexMessage = {
					type: 'error',
					text: data.detail || 'Fehler beim Herunterladen der Yahoo Finance Daten.'
				};
			}
		} catch (e: any) {
			downloadIndexMessage = {
				type: 'error',
				text: e.message || 'Netzwerkfehler beim Herunterladen.'
			};
		} finally {
			isDownloadingIndex = false;
		}
	}

	async function handleFileUpload(fileList: FileList | File[] | null) {
		if (!fileList || fileList.length === 0) return;
		isUploading = true;
		uploadMessage = null;
		const formData = new FormData();
		for (let i = 0; i < fileList.length; i++) {
			formData.append('files', fileList[i]);
		}
		formData.append('symbol', dataSymbol);
		formData.append('auto_extract_index', autoExtractIndex ? 'true' : 'false');
		formData.append('data_type', uploadDataType);
		formData.append('clean_overwrite', cleanOverwrite ? 'true' : 'false');

		try {
			const res = await fetch('/api/data/upload', {
				method: 'POST',
				body: formData
			});
			const data = await res.json();
			if (res.ok) {
				uploadMessage = {
					type: 'success',
					text: `${data.files_processed} Datei(en) erfolgreich verarbeitet (${data.clean_overwrite ? 'Clean Overwrite' : (uploadDataType === 'AUTO' ? 'Auto-Erkennung' : uploadDataType)})! ${data.total_rows_uploaded.toLocaleString()} Zeilen verarbeitet.`,
					details: data.details
				};
				await loadDataStatus();
			} else {
				uploadMessage = {
					type: 'error',
					text: data.detail || 'Fehler beim Hochladen der Parquet-Dateien.'
				};
			}
		} catch (e: any) {
			uploadMessage = {
				type: 'error',
				text: e.message || 'Netzwerkfehler beim Upload.'
			};
		} finally {
			isUploading = false;
			if (fileInputElement) fileInputElement.value = '';
		}
	}

	async function deleteParquetFile(filename: string) {
		if (!confirm(`Möchtest du die Datei '${filename}' wirklich dauerhaft aus dem Speicher löschen?`)) {
			return;
		}
		isDeletingFile = true;
		try {
			const res = await fetch(`/api/data/file?symbol=${encodeURIComponent(dataSymbol)}&filename=${encodeURIComponent(filename)}`, {
				method: 'DELETE'
			});
			const data = await res.json();
			if (res.ok) {
				uploadMessage = {
					type: 'success',
					text: data.message || `Datei '${filename}' wurde erfolgreich gelöscht.`
				};
				await loadDataStatus();
			} else {
				uploadMessage = {
					type: 'error',
					text: data.detail || 'Fehler beim Löschen der Datei.'
				};
			}
		} catch (e: any) {
			uploadMessage = {
				type: 'error',
				text: e.message || 'Netzwerkfehler beim Löschen.'
			};
		} finally {
			isDeletingFile = false;
		}
	}

	async function pruneMockDays() {
		if (!confirm(`Sollen alle künstlichen Mock-/Dummy-Tage (< 100 Zeilen) für ${dataSymbol} automatisch bereinigt werden?`)) {
			return;
		}
		isPruningMock = true;
		try {
			const res = await fetch(`/api/data/prune-mock?symbol=${encodeURIComponent(dataSymbol)}&min_contracts=100`, {
				method: 'POST'
			});
			const data = await res.json();
			if (res.ok) {
				uploadMessage = {
					type: 'success',
					text: data.message || 'Dummy-Daten erfolgreich bereinigt!'
				};
				await loadDataStatus();
			} else {
				uploadMessage = {
					type: 'error',
					text: data.detail || 'Fehler bei der Bereinigung.'
				};
			}
		} catch (e: any) {
			uploadMessage = {
				type: 'error',
				text: e.message || 'Netzwerkfehler bei der Bereinigung.'
			};
		} finally {
			isPruningMock = false;
		}
	}

	async function runThetaDataSync() {
		isThetaSyncing = true;
		thetadataLog = null;
		try {
			const res = await fetch('/api/data/sync-thetadata', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					symbol: dataSymbol,
					start_date: thetadataStartDate || null,
					end_date: thetadataEndDate || null,
					mock: thetadataMock,
					sync_target: thetadataSyncTarget
				})
			});

			const data = await res.json();
			thetadataLog = data.log || (data.status === 'SUCCESS' ? 'Synchronisation erfolgreich abgeschlossen.' : JSON.stringify(data));
			if (res.ok && data.status === 'SUCCESS') {
				await loadDataStatus();
			}
		} catch (e: any) {
			thetadataLog = 'Fehler: ' + (e.message || String(e));
		} finally {
			isThetaSyncing = false;
		}
	}

	async function triggerExtractIndex() {
		isExtractingIndex = true;
		try {
			const res = await fetch('/api/data/extract-index', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ symbol: dataSymbol })
			});
			if (res.ok) {
				await loadDataStatus();
			}
		} catch (e) {
			console.error('Index extract error:', e);
		} finally {
			isExtractingIndex = false;
		}
	}
</script>

<!-- Data Management & Parquet Upload Studio -->
<div class="flex flex-col gap-6 max-w-7xl mx-auto w-full pb-16">
	<!-- Header Row -->
	<div class="flex flex-wrap items-center justify-between gap-4">
		<div>
			<div class="flex flex-wrap items-center gap-2.5">
				<h2 class="text-xl font-bold tracking-tight text-white flex items-center gap-2">
					<Database class="h-6 w-6 text-sky-400" />
					Marktdaten & Parquet Speicher
				</h2>
				<span class="rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-400 border border-emerald-500/20 whitespace-nowrap flex-shrink-0">
					Polars Snappy DB
				</span>
			</div>
			<p class="text-xs text-slate-400 mt-1">
				Lade historische Optionen-Parquets hoch, verwalte deine Datenbestände und synchronisiere aktuelle Markttage via ThetaData.
			</p>
		</div>

		<!-- Symbol Selector & Quick Actions -->
		<div class="flex flex-wrap items-center gap-2.5 sm:gap-3 w-full sm:w-auto">
			<div class="flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-lg px-3 py-2 sm:py-1.5 w-full sm:w-auto">
				<span class="text-xs font-semibold text-slate-400">Symbol:</span>
				<select
					value={dataSymbol}
					onchange={(e) => onSymbolChange((e.target as HTMLSelectElement).value)}
					class="flex-1 sm:flex-initial bg-transparent text-xs font-bold text-sky-400 focus:outline-none min-w-0"
				>
					{#each DEFAULT_SYMBOLS as sym}
						<option value={sym.code} class="bg-slate-900 text-white">{sym.label}</option>
					{/each}
					{#if !DEFAULT_SYMBOLS.some((s) => s.code === dataSymbol)}
						<option value={dataSymbol} class="bg-slate-900 text-white">{dataSymbol}</option>
					{/if}
				</select>
			</div>

			<button
				onclick={downloadYahooIndex}
				disabled={isDownloadingIndex || isDataLoading}
				title="Historische OHLC-Daten (ab 2010) kostenlos via Yahoo Finance synchronisieren"
				class="flex-1 sm:flex-initial flex items-center justify-center gap-1.5 rounded-lg border border-sky-600/50 bg-sky-950/70 hover:bg-sky-900/80 px-3 py-2 sm:py-1.5 text-xs font-semibold text-sky-300 hover:text-white transition shadow-sm disabled:opacity-50 whitespace-nowrap"
			>
				{#if isDownloadingIndex}
					<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
					<span>Lade Yahoo OHLC...</span>
				{:else}
					<Download class="h-3.5 w-3.5 text-sky-400" />
					<span>Yahoo OHLC laden</span>
				{/if}
			</button>

			<button
				onclick={() => loadDataStatus()}
				disabled={isDataLoading || isDownloadingIndex}
				class="flex-1 sm:flex-initial flex items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 sm:py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition whitespace-nowrap"
			>
				<RefreshCw class="h-3.5 w-3.5 {isDataLoading ? 'animate-spin' : ''}" />
				Aktualisieren
			</button>
		</div>
	</div>

	{#if downloadIndexMessage}
		<div class="rounded-xl border {downloadIndexMessage.type === 'success' ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300' : 'border-rose-500/30 bg-rose-500/10 text-rose-300'} p-3 text-xs flex items-center justify-between">
			<div class="flex items-center gap-2">
				{#if downloadIndexMessage.type === 'success'}
					<Check class="h-4 w-4 text-emerald-400" />
				{:else}
					<CircleAlert class="h-4 w-4 text-rose-400" />
				{/if}
				<span>{downloadIndexMessage.text}</span>
			</div>
			<button onclick={() => (downloadIndexMessage = null)} class="text-slate-400 hover:text-white">
				<X class="h-4 w-4" />
			</button>
		</div>
	{/if}

	<!-- Status Cards Overview -->
	<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
		<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm flex items-start justify-between">
			<div>
				<span class="text-[11px] font-medium text-slate-400 uppercase tracking-wider">Parquet-Dateien</span>
				<p class="text-xl font-bold text-white mt-1">
					{dataStatus?.total_files || 0}
					<span class="text-xs font-normal text-slate-400">Jahresdateien</span>
				</p>
				<span class="text-[11px] text-slate-400 mt-0.5 block">
					Gesamt: {dataStatus?.total_size_mb || 0} MB
				</span>
			</div>
			<div class="rounded-lg bg-sky-500/10 p-2.5 text-sky-400">
				<HardDrive class="h-5 w-5" />
			</div>
		</div>

		<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm flex items-start justify-between">
			<div>
				<span class="text-[11px] font-medium text-slate-400 uppercase tracking-wider">Optionen-Zeilen</span>
				<p class="text-xl font-bold text-sky-400 mt-1">
					{(dataStatus?.total_rows || 0).toLocaleString()}
				</p>
				<span class="text-[11px] text-slate-400 mt-0.5 block">
					EOD Optionen & Greeks
				</span>
			</div>
			<div class="rounded-lg bg-indigo-500/10 p-2.5 text-indigo-400">
				<FileSpreadsheet class="h-5 w-5" />
			</div>
		</div>

		<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm flex items-start justify-between">
			<div>
				<span class="text-[11px] font-medium text-slate-400 uppercase tracking-wider">Historien-Spanne</span>
				<p class="text-sm font-semibold text-white mt-1">
					{#if dataStatus?.date_range?.start}
						{formatDateOnly(dataStatus.date_range.start)} &rarr; {formatDateOnly(dataStatus.date_range.end)}
					{:else}
						<span class="text-slate-400">Keine Daten vorhanden</span>
					{/if}
				</p>
				<span class="text-[11px] text-slate-400 mt-0.5 block">
					{dataStatus?.index_file?.trading_days ? `${dataStatus.index_file.trading_days} Handelstage im Index` : 'Index noch nicht extrahiert'}
				</span>
			</div>
			<div class="rounded-lg bg-emerald-500/10 p-2.5 text-emerald-400">
				<Calendar class="h-5 w-5" />
			</div>
		</div>

		<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-sm flex items-start justify-between">
			<div>
				<span class="text-[11px] font-medium text-slate-400 uppercase tracking-wider">ThetaData Integration</span>
				<div class="mt-1 flex items-center gap-1.5">
					{#if dataStatus?.thetadata?.has_credentials}
						<span class="inline-flex items-center gap-1 text-xs font-semibold text-emerald-400">
							<span class="h-2 w-2 rounded-full bg-emerald-400 animate-pulse"></span>
							Credentials aktiv
						</span>
					{:else}
						<span class="inline-flex items-center gap-1 text-xs font-medium text-amber-400">
							<span class="h-2 w-2 rounded-full bg-amber-400"></span>
							Offline / Mock bereit
						</span>
					{/if}
				</div>
				<span class="text-[11px] text-slate-400 mt-0.5 block">
					Zusammenführung & Greeks
				</span>
			</div>
			<div class="rounded-lg bg-purple-500/10 p-2.5 text-purple-400">
				<Bot class="h-5 w-5" />
			</div>
		</div>
	</div>

	<!-- Upload Zone -->
	<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-5 shadow-sm">
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<div>
				<h3 class="text-sm font-bold text-white flex items-center gap-2">
					<Upload class="h-4 w-4 text-sky-400" />
					Parquet-Dateien hochladen
				</h3>
				<p class="text-xs text-slate-400 mt-0.5">
					Ziehe .parquet-Dateien direkt hier hinein oder wähle sie aus. Das System unterscheidet automatisch oder nach deiner Vorgabe zwischen Optionen und Index.
				</p>
			</div>

			<div class="flex flex-wrap items-center gap-3">
				<div class="flex items-center rounded-lg bg-slate-950 p-1 border border-slate-800 text-xs">
					<span class="text-[11px] font-semibold text-slate-400 px-2">Dateityp:</span>
					<button
						type="button"
						onclick={() => (uploadDataType = 'AUTO')}
						class="rounded px-2.5 py-1 text-xs font-medium transition {uploadDataType === 'AUTO' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
					>
						Auto-Erkennung
					</button>
					<button
						type="button"
						onclick={() => (uploadDataType = 'OPTIONS')}
						class="rounded px-2.5 py-1 text-xs font-medium transition {uploadDataType === 'OPTIONS' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
					>
						Optionen EOD
					</button>
					<button
						type="button"
						onclick={() => (uploadDataType = 'INDEX')}
						class="rounded px-2.5 py-1 text-xs font-medium transition {uploadDataType === 'INDEX' ? 'bg-emerald-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
					>
						Index EOD
					</button>
				</div>

				<label class="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
					<input type="checkbox" bind:checked={autoExtractIndex} class="rounded border-slate-700 bg-slate-800 text-sky-500" />
					Index auto-sync
				</label>

				<label class="flex items-center gap-1.5 text-xs text-amber-300 cursor-pointer" title="Ersetzt betroffene Jahresdateien komplett, anstatt sie mit bestehenden Zeilen zu mergen.">
					<input type="checkbox" bind:checked={cleanOverwrite} class="rounded border-amber-600 bg-slate-800 text-amber-500" />
					<span>Clean Overwrite</span>
				</label>
			</div>
		</div>

		<div
			role="button"
			tabindex="0"
			ondragover={(e) => { e.preventDefault(); isDraggingFiles = true; }}
			ondragleave={(e) => { e.preventDefault(); isDraggingFiles = false; }}
			ondrop={(e) => {
				e.preventDefault();
				isDraggingFiles = false;
				if (e.dataTransfer?.files) handleFileUpload(e.dataTransfer.files);
			}}
			onclick={() => fileInputElement?.click()}
			onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') fileInputElement?.click(); }}
			class="flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-8 text-center transition cursor-pointer {isDraggingFiles ? 'border-sky-400 bg-sky-500/10' : 'border-slate-700 hover:border-slate-500 bg-slate-950/50'}"
		>
			<input
				type="file"
				multiple
				accept=".parquet,.pqt"
				bind:this={fileInputElement}
				onchange={(e) => handleFileUpload(e.currentTarget.files)}
				class="hidden"
			/>
			{#if isUploading}
				<div class="flex flex-col items-center gap-3">
					<RefreshCw class="h-8 w-8 text-sky-400 animate-spin" />
					<p class="text-sm font-semibold text-white">Parquet-Dateien werden verarbeitet und zusammengeführt...</p>
					<p class="text-xs text-slate-400">Spalten werden normalisiert, Duplikate bereinigt und Snappy-Parquets geschrieben.</p>
				</div>
			{:else}
				<div class="flex flex-col items-center gap-2">
					<div class="rounded-full bg-sky-500/10 p-3 text-sky-400 mb-1">
						<Upload class="h-6 w-6" />
					</div>
					<p class="text-sm font-semibold text-white">
						Dateien hierher ziehen oder <span class="text-sky-400 underline underline-offset-2">durchsuchen</span>
					</p>
					<p class="text-xs text-slate-400 max-w-lg">
						Unterstützt einzelne oder mehrere <code class="text-sky-300">.parquet</code> Dateien (z.B. <code class="text-slate-300">spx_eod_2023.parquet</code>). Die Optionen werden nach Kalenderjahren gruppiert und automatisch in den Speicher integriert.
					</p>
				</div>
			{/if}
		</div>

		{#if uploadMessage}
			<div class="mt-4 rounded-lg p-3.5 text-xs flex items-start gap-3 {uploadMessage.type === 'success' ? 'bg-emerald-950/50 text-emerald-300 border border-emerald-800' : 'bg-rose-950/50 text-rose-300 border border-rose-800'}">
				{#if uploadMessage.type === 'success'}
					<Check class="h-4 w-4 flex-shrink-0 text-emerald-400 mt-0.5" />
				{:else}
					<CircleAlert class="h-4 w-4 flex-shrink-0 text-rose-400 mt-0.5" />
				{/if}
				<div class="flex-1">
					<p class="font-medium">{uploadMessage.text}</p>
					{#if uploadMessage.details}
						<ul class="mt-2 space-y-1.5 text-[11px] text-slate-300">
							{#each uploadMessage.details as d}
								<li class="flex items-center gap-2">
									<span class="rounded px-1.5 py-0.5 text-[10px] font-bold uppercase {d.file_type === 'index' ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30' : 'bg-sky-500/20 text-sky-400 border border-sky-500/30'}">
										{d.file_type === 'index' ? 'Index EOD' : 'Optionen EOD'}
									</span>
									<strong>{d.filename || 'Datei'}:</strong>
									<span>{d.message || `${d.rows_uploaded || d.rows_processed} Zeilen`}</span>
								</li>
							{/each}
						</ul>
					{/if}
				</div>
				<button onclick={() => (uploadMessage = null)} class="text-slate-400 hover:text-white">
					<X class="h-4 w-4" />
				</button>
			</div>
		{/if}
	</div>

	<!-- ThetaData Synchronisation & Merge Studio -->
	<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-5 shadow-sm">
		<div class="flex flex-wrap items-center justify-between gap-3 mb-3">
			<div>
				<h3 class="text-sm font-bold text-white flex items-center gap-2">
					<RefreshCw class="h-4 w-4 text-purple-400" />
					ThetaData Marktdaten-Zusammenführung (EOD & Greeks)
				</h3>
				<p class="text-xs text-slate-400 mt-0.5">
					Ruft neue Marktdaten ab, berechnet Greeks (Delta, Gamma, Vega, Theta, Rho) via SOFR-Zinsen und führt sie nahtlos mit bestehenden Jahres-Parquets zusammen.
				</p>
			</div>

			<div class="flex items-center gap-2">
				<button
					onclick={triggerExtractIndex}
					disabled={isExtractingIndex}
					class="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition"
				>
					<FileSpreadsheet class="h-3.5 w-3.5 {isExtractingIndex ? 'animate-spin' : ''}" />
					Index-Historie neu extrahieren
				</button>
			</div>
		</div>

		<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 bg-slate-950/60 p-3.5 rounded-lg border border-slate-800">
			<div>
				<label for="thetadata-start-date" class="text-[11px] font-semibold text-slate-400 block mb-1">Startdatum (optional)</label>
				<input
					id="thetadata-start-date"
					type="date"
					bind:value={thetadataStartDate}
					placeholder="YYYY-MM-DD"
					class="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
				/>
			</div>
			<div>
				<label for="thetadata-end-date" class="text-[11px] font-semibold text-slate-400 block mb-1">Enddatum (optional)</label>
				<input
					id="thetadata-end-date"
					type="date"
					bind:value={thetadataEndDate}
					placeholder="YYYY-MM-DD"
					class="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
				/>
			</div>
			<div>
				<label for="thetadata-sync-target" class="text-[11px] font-semibold text-slate-400 block mb-1">Sync-Ziel</label>
				<select
					id="thetadata-sync-target"
					bind:value={thetadataSyncTarget}
					class="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
				>
					<option value="all">Optionen & Index EOD</option>
					<option value="index">Nur Index EOD</option>
					<option value="options">Nur Optionen EOD</option>
				</select>
			</div>
			<div class="flex flex-col justify-end">
				<label class="flex items-center gap-2 text-xs text-slate-300 cursor-pointer pb-2">
					<input type="checkbox" bind:checked={thetadataMock} class="rounded border-slate-700 bg-slate-800 text-sky-500" />
					Mock-Modus (offline)
				</label>
			</div>
			<div class="flex flex-col justify-end">
				<button
					onclick={runThetaDataSync}
					disabled={isThetaSyncing}
					class="flex items-center justify-center gap-2 rounded-md bg-purple-600 px-3 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-50 transition shadow-sm"
				>
					<RefreshCw class="h-3.5 w-3.5 {isThetaSyncing ? 'animate-spin' : ''}" />
					{isThetaSyncing ? 'Synchronisiere...' : 'Sync starten'}
				</button>
			</div>
		</div>

		{#if thetadataLog}
			<div class="mt-3 rounded-lg border border-slate-800 bg-slate-950 p-3">
				<div class="flex items-center justify-between mb-1.5">
					<span class="text-[10px] uppercase font-bold text-slate-400 tracking-wider">Sync Protokoll</span>
					<button onclick={() => (thetadataLog = null)} class="text-slate-400 hover:text-white text-[11px]">Schließen</button>
				</div>
				<pre class="font-mono text-[11px] text-slate-300 overflow-x-auto whitespace-pre-wrap max-h-48">{thetadataLog}</pre>
			</div>
		{/if}
	</div>

	<!-- Parquet File Explorer Table -->
	<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-5 shadow-sm">
		<div class="flex items-center justify-between mb-3">
			<div>
				<h3 class="text-sm font-bold text-white flex items-center gap-2">
					<HardDrive class="h-4 w-4 text-emerald-400" />
					Vorhandene Parquet-Archive ({dataSymbol})
				</h3>
				<p class="text-xs text-slate-400 mt-0.5">
					Übersicht aller partitionierten Jahres-Dateien in <code class="text-sky-300">historical_data/{dataSymbol}/parquet/</code>
				</p>
			</div>
			<div class="flex items-center gap-3">
				<button
					onclick={pruneMockDays}
					disabled={isPruningMock || !dataStatus?.parquet_files?.length}
					title="Entfernt automatisch unvollständige Mock-/Dummy-Tage (< 100 Zeilen) aus allen Dateien"
					class="flex items-center gap-1.5 rounded-lg bg-amber-500/10 border border-amber-500/20 px-2.5 py-1 text-xs font-medium text-amber-300 hover:bg-amber-500/20 disabled:opacity-50 transition"
				>
					<Sparkles class="h-3.5 w-3.5 {isPruningMock ? 'animate-spin' : ''}" />
					<span>Dummy-Tage bereinigen</span>
				</button>

				<span class="text-xs font-mono text-slate-400">
					{dataStatus?.parquet_files?.length || 0} Dateien
				</span>
			</div>
		</div>

		{#if !dataStatus?.parquet_files || dataStatus.parquet_files.length === 0}
			<div class="rounded-lg border border-dashed border-slate-800 p-8 text-center text-slate-500">
				<Database class="h-8 w-8 mx-auto mb-2 text-slate-600" />
				<p class="text-sm font-medium">Noch keine Parquet-Dateien für {dataSymbol} vorhanden.</p>
				<p class="text-xs mt-1">Lade oben deine Jahresdateien hoch oder starte die ThetaData Synchronisation.</p>
			</div>
		{:else}
			<div class="overflow-x-auto rounded-lg border border-slate-800">
				<table class="w-full text-left text-xs">
					<thead class="bg-slate-950 text-[10px] uppercase text-slate-400 border-b border-slate-800">
						<tr>
							<th class="p-3">Dateiname</th>
							<th class="p-3">Jahr</th>
							<th class="p-3">Optionen-Zeilen</th>
							<th class="p-3">Datumsbereich</th>
							<th class="p-3">Dateigröße</th>
							<th class="p-3">Zuletzt aktualisiert</th>
							<th class="p-3 text-right">Aktionen</th>
						</tr>
					</thead>
					<tbody class="divide-y divide-slate-800 font-mono text-[11px]">
						{#each dataStatus.parquet_files as f}
							<tr class="hover:bg-slate-800/40">
								<td class="p-3 font-sans font-medium text-slate-200 flex items-center gap-2">
									<FileSpreadsheet class="h-4 w-4 text-sky-400 flex-shrink-0" />
									<span>{f.filename}</span>
								</td>
								<td class="p-3 font-semibold text-white">{f.year || 'N/A'}</td>
								<td class="p-3 font-bold text-sky-400">{(f.rows || 0).toLocaleString()}</td>
								<td class="p-3 text-slate-300">
									{#if f.min_date}
										{f.min_date} &rarr; {f.max_date}
									{:else}
										-
									{/if}
								</td>
								<td class="p-3 text-slate-300">{f.size_mb} MB</td>
								<td class="p-3 text-slate-400 text-[10px]">{f.modified_at || '-'}</td>
								<td class="p-3 text-right font-sans">
									<button
										onclick={() => deleteParquetFile(f.filename)}
										disabled={isDeletingFile}
										title="Datei '{f.filename}' dauerhaft löschen"
										class="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-rose-400 hover:text-white hover:bg-rose-500/20 transition disabled:opacity-50"
									>
										<Trash2 class="h-3.5 w-3.5" />
										<span>Löschen</span>
									</button>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}

		<!-- Underlying Index Info -->
		{#if dataStatus?.index_file?.exists}
			<div class="mt-4 rounded-lg border border-slate-800 bg-slate-950/70 p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
				<div class="flex items-center gap-3">
					<div class="rounded-lg bg-emerald-500/10 p-2 text-emerald-400">
						<Check class="h-4 w-4" />
					</div>
					<div>
						<p class="font-semibold text-white">
							Underlying Index Historie: <code class="text-emerald-300">{dataStatus.index_file.filename}</code>
						</p>
						<p class="text-[11px] text-slate-400 mt-0.5">
							{dataStatus.index_file.trading_days} Handelstage ({dataStatus.index_file.min_date} &rarr; {dataStatus.index_file.max_date}) &bull; {dataStatus.index_file.size_mb} MB
						</p>
					</div>
				</div>
				<div class="flex items-center gap-2">
					{#if dataStatus.index_file.has_ohlc}
						<span class="text-[11px] text-sky-400 font-semibold bg-sky-950/80 px-2.5 py-1 rounded border border-sky-800/60">
							✓ Vollständige OHLCV (Wilder ATR)
						</span>
					{:else}
						<span class="text-[11px] text-amber-400 font-medium bg-amber-950/80 px-2.5 py-1 rounded border border-amber-800/60">
							⚠️ Nur Schlusskurse (OHLC empfohlen)
						</span>
					{/if}
					<span class="text-[11px] text-emerald-400 font-medium bg-emerald-950/60 px-2.5 py-1 rounded border border-emerald-800/50">
						Bereit für Backtests
					</span>
				</div>
			</div>
		{/if}
	</div>
</div>
