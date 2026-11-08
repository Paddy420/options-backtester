<script lang="ts">
	import { onMount } from 'svelte';
	import {
		Play,
		Bot,
		Send,
		Sparkles,
		Flame,
		BarChart3,
		GitBranch,
		ShieldCheck,
		Terminal,
		RefreshCw,
		Sliders,
		TrendingUp,
		Layers,
		ChevronLeft,
		ChevronRight
	} from 'lucide-svelte';

	// State
	let activeTab = $state<'copilot' | 'lab' | 'experiments'>('copilot');

	// Resizable & Collapsible Agent Panel State
	let isChatOpen = $state(true);
	let chatWidth = $state(440); // default width in pixels
	let isDragging = $state(false);

	function startResizing(e: PointerEvent | MouseEvent) {
		isDragging = true;
		const startX = e.clientX;
		const startWidth = chatWidth;

		function onPointerMove(moveEvent: PointerEvent | MouseEvent) {
			const delta = moveEvent.clientX - startX;
			const newWidth = Math.max(280, Math.min(window.innerWidth * 0.7, startWidth + delta));
			chatWidth = newWidth;
		}

		function onPointerUp() {
			isDragging = false;
			window.removeEventListener('pointermove', onPointerMove);
			window.removeEventListener('pointerup', onPointerUp);
		}

		window.addEventListener('pointermove', onPointerMove);
		window.addEventListener('pointerup', onPointerUp);
	}

	// Active Strategy Parameters
	let initialCapital = $state(100000);
	let targetDte = $state(30);
	let targetDelta = $state(0.20);
	let riskPct = $state(0.015);
	let weekdays = $state<number[]>([0, 2, 4]);
	let profitTargetPct = $state(0.50);
	let stopLossPct = $state(2.00);
	let policyCode = $state<string>('');

	// Chat State
	let chatMessages = $state<Array<{ role: 'user' | 'agent'; text: string; code?: string }>>([
		{
			role: 'agent',
			text: 'Hallo Patrick! Ich bin dein agentischer Options-Co-Pilot. Du kannst mit mir Strategien diskutieren (z.B. "Wie verteidigen wir Short Puts am besten?"), mich anweisen neue Roll- oder Sizing-Regeln zu schreiben, oder mich im Research Lab autonome Hypothesen-Zyklen durchlaufen lassen.'
		}
	]);
	let chatInput = $state('');
	let isChatLoading = $state(false);
	let chatScrollArea = $state<HTMLDivElement | null>(null);

	$effect(() => {
		if (chatMessages.length && chatScrollArea) {
			chatScrollArea.scrollTop = chatScrollArea.scrollHeight;
		}
	});

	// Backtest Results State
	let isRunningBacktest = $state(false);
	let backtestMetrics = $state<any>(null);
	let equityCurve = $state<Array<{ quote_date: string; total_equity: number }>>([]);
	let trades = $state<any[]>([]);

	// Autonomous Lab State
	let researchGoal = $state('Optimiere SPX 20-Delta Put Spreads für Sharpe > 1.3 und MaxDD < 10%');
	let maxIterations = $state(3);
	let isSweeping = $state(false);
	let sweepStatus = $state('Bereit');
	let sweepLogs = $state<any[]>([]);
	let sweepResults = $state<any[]>([]);

	// Experiments Leaderboard State
	let topExperiments = $state<any[]>([]);
	let selectedSort = $state('sharpe_ratio');

	onMount(() => {
		loadTopExperiments();
	});

	async function loadTopExperiments() {
		try {
			const res = await fetch(`/api/experiments/top?metric=${selectedSort}&limit=10`);
			if (res.ok) {
				topExperiments = await res.json();
			}
		} catch (e) {
			console.warn('Backend not yet reachable on static build:', e);
		}
	}

	async function sendMessage() {
		if (!chatInput.trim() || isChatLoading) return;
		const userMsg = chatInput.trim();
		chatMessages.push({ role: 'user', text: userMsg });
		chatInput = '';
		isChatLoading = true;

		const currentCfg = {
			initial_capital: initialCapital,
			target_dte: targetDte,
			target_delta: targetDelta,
			risk_pct: riskPct,
			profit_target_pct: profitTargetPct,
			stop_loss_pct: stopLossPct,
			policy_code: policyCode || undefined
		};

		try {
			const res = await fetch('/api/agent/discuss', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					user_message: userMsg,
					current_config: currentCfg,
					chat_history: chatMessages.map((m) => ({ role: m.role, content: m.text }))
				})
			});
			if (res.ok) {
				const data = await res.json();
				chatMessages.push({
					role: 'agent',
					text: data.reply,
					code: data.policy_code
				});
				if (data.policy_code) {
					policyCode = data.policy_code;
				}
			} else {
				chatMessages.push({
					role: 'agent',
					text: 'Fehler beim Abrufen der Agentenantwort. Bitte prüfe die Verbindung.'
				});
			}
		} catch (e) {
			chatMessages.push({
				role: 'agent',
				text: `Verbindungsfehler: ${e}`
			});
		} finally {
			isChatLoading = false;
		}
	}

	async function runActiveBacktest() {
		isRunningBacktest = true;
		try {
			const payload = {
				start_date: '2023-01-01',
				end_date: '2023-12-31',
				initial_capital: initialCapital,
				slippage: 0.05,
				index_file_path: 'historical_data/SPX/spx_index_history.parquet',
				options_dir: 'historical_data/SPX/parquet',
				legs: [
					{
						action: 'SELL',
						option_type: 'P',
						target_delta: targetDelta,
						target_dte: targetDte,
						contracts: 1
					},
					{
						action: 'BUY',
						option_type: 'P',
						target_delta: Math.max(0.05, targetDelta - 0.10),
						target_dte: targetDte,
						contracts: 1
					}
				],
				entry_filters: { weekdays: weekdays },
				exit_rules: {
					profit_target_pct: profitTargetPct,
					stop_loss_pct: stopLossPct,
					dte_limit: 2
				},
				sizing_mode: 'RISK_PCT',
				risk_pct: riskPct,
				policy_code: policyCode || undefined
			};

			const res = await fetch('/api/backtest/run', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			});
			if (res.ok) {
				const data = await res.json();
				backtestMetrics = data.metrics;
				trades = data.trades || [];
				equityCurve = (data.daily_records || []).map((r: any) => ({
					quote_date: r.quote_date,
					total_equity: r.total_equity
				}));
			} else {
				const err = await res.json();
				alert(`Backtest Fehler: ${err.detail || err.message}`);
			}
		} catch (e) {
			alert(`Verbindungsfehler beim Backtest: ${e}`);
		} finally {
			isRunningBacktest = false;
		}
	}

	function startSweepWebSocket() {
		isSweeping = true;
		sweepLogs = [];
		sweepResults = [];
		sweepStatus = 'Initialisiere WebSocket Verbindung...';

		const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
		const wsUrl = `${protocol}//${window.location.host}/ws/research/sweep`;
		const ws = new WebSocket(wsUrl);

		ws.onopen = () => {
			sweepStatus = 'Verbindung hergestellt. Sende Forschungsauftrag...';
			ws.send(
				JSON.stringify({
					goal_prompt: researchGoal,
					max_iterations: maxIterations,
					base_config: {
						start_date: '2020-01-01',
						end_date: '2023-12-31',
						initial_capital: initialCapital,
						slippage: 0.05,
						index_file_path: 'historical_data/SPX/spx_index_history.parquet',
						options_dir: 'historical_data/SPX/parquet',
						legs: [
							{
								action: 'SELL',
								option_type: 'P',
								target_delta: targetDelta,
								target_dte: targetDte,
								contracts: 1
							}
						],
						risk_pct: riskPct
					}
				})
			);
		};

		ws.onmessage = (event) => {
			const msg = JSON.parse(event.data);
			if (msg.type === 'PROGRESS') {
				sweepStatus = `Iteration ${msg.data.iteration || ''}: ${msg.data.status || ''} ${msg.data.hypothesis ? '- ' + msg.data.hypothesis : ''}`;
				sweepLogs.push(msg.data);
			} else if (msg.type === 'COMPLETED') {
				sweepStatus = 'Forschungszyklus erfolgreich abgeschlossen!';
				sweepResults = msg.results || [];
				isSweeping = false;
				loadTopExperiments();
				ws.close();
			} else if (msg.type === 'ERROR') {
				sweepStatus = `Fehler: ${msg.error}`;
				isSweeping = false;
				ws.close();
			}
		};

		ws.onerror = (e) => {
			sweepStatus = `WebSocket Fehler.`;
			isSweeping = false;
		};
	}
</script>

<div class="flex h-screen w-full flex-col bg-slate-950 font-sans text-slate-100 antialiased">
	<!-- Top Navigation Bar -->
	<header class="flex h-14 items-center justify-between border-b border-slate-800 bg-slate-900 px-6">
		<div class="flex items-center gap-3">
			<div class="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/20 text-sky-400">
				<TrendingUp class="h-5 w-5" />
			</div>
			<div>
				<h1 class="text-sm font-bold tracking-tight text-white">Options Backtester & Lab</h1>
				<p class="text-[11px] text-slate-400">Vectorized Polars Engine & Gemini 3.8 Flash</p>
			</div>
		</div>

		<!-- Navigation Tabs -->
		<div class="flex items-center gap-1 rounded-lg bg-slate-950/60 p-1 border border-slate-800">
			<button
				onclick={() => (activeTab = 'copilot')}
				class="flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium transition {activeTab ===
				'copilot'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white'}"
			>
				<Bot class="h-3.5 w-3.5" />
				Strategy Co-Pilot
			</button>
			<button
				onclick={() => (activeTab = 'lab')}
				class="flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium transition {activeTab ===
				'lab'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white'}"
			>
				<Sparkles class="h-3.5 w-3.5" />
				Research Lab
			</button>
			<button
				onclick={() => {
					activeTab = 'experiments';
					loadTopExperiments();
				}}
				class="flex items-center gap-2 rounded-md px-3 py-1.5 text-xs font-medium transition {activeTab ===
				'experiments'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white'}"
			>
				<BarChart3 class="h-3.5 w-3.5" />
				Leaderboard
			</button>
		</div>

		<div class="flex items-center gap-3">
			<span class="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-400 border border-emerald-500/20">
				<span class="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
				Dokploy Live
			</span>
		</div>
	</header>

	<!-- Main Workspace Area -->
	<main class="flex-1 overflow-hidden p-4">
		{#if activeTab === 'copilot'}
			<div class="flex h-full w-full gap-0 overflow-hidden relative">
				{#if isChatOpen}
					<!-- Left Column: Strategy Co-Pilot Chat -->
					<div
						style="width: {chatWidth}px; min-width: 280px; max-width: 70vw;"
						class="flex h-full min-h-0 flex-shrink-0 flex-col rounded-xl border border-slate-800 bg-slate-900/70 p-4 shadow-xl transition-[width] {isDragging ? 'transition-none select-none' : 'duration-150'}"
					>
						<div class="mb-3 flex flex-shrink-0 items-center justify-between border-b border-slate-800 pb-3">
							<div class="flex items-center gap-2">
								<Bot class="h-4 w-4 text-sky-400" />
								<h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">
									Strategie Co-Pilot
								</h2>
							</div>
							<div class="flex items-center gap-2">
								<span class="text-[11px] text-slate-500">Gemini 3.8 Flash</span>
								<button
									onclick={() => (isChatOpen = false)}
									title="Agent Chat einklappen"
									class="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white transition"
								>
									<ChevronLeft class="h-4 w-4" />
								</button>
							</div>
						</div>

						<!-- Chat Messages Scroll Area -->
						<div bind:this={chatScrollArea} class="flex-1 min-h-0 space-y-3 overflow-y-auto pr-1.5 text-xs">
							{#each chatMessages as msg}
								<div class="flex flex-col {msg.role === 'user' ? 'items-end' : 'items-start'}">
									<div
										class="max-w-[88%] rounded-xl px-3.5 py-2.5 leading-relaxed shadow-sm {msg.role ===
										'user'
											? 'bg-sky-600 text-white'
											: 'bg-slate-800/80 text-slate-200 border border-slate-700/50'}"
									>
										<p class="whitespace-pre-wrap">{msg.text}</p>
										{#if msg.code}
											<div class="mt-2 rounded-lg bg-slate-950 p-2.5 font-mono text-[11px] text-emerald-400 border border-slate-800">
												<div class="mb-1 flex items-center justify-between text-[10px] text-slate-500 border-b border-slate-800 pb-1">
													<span>Synthesized Policy</span>
													<ShieldCheck class="h-3 w-3 text-emerald-400" />
												</div>
												<pre class="overflow-x-auto">{msg.code}</pre>
											</div>
										{/if}
									</div>
								</div>
							{/each}
							{#if isChatLoading}
								<div class="flex items-center gap-2 text-slate-400 text-xs italic">
									<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
									Agent analysiert und formuliert Logik...
								</div>
							{/if}
						</div>

						<!-- Quick Prompt Buttons -->
						<div class="my-2 flex flex-shrink-0 flex-wrap gap-1.5">
							<button
								onclick={() =>
									(chatInput = 'Rolle den Short Put bei 0.30 Delta auf 30 DTE, wenn mindestens 0.20$ Credit entsteht.')}
								class="rounded-full bg-slate-800/80 px-2.5 py-1 text-[10px] text-slate-400 hover:bg-slate-700 hover:text-white transition"
							>
								+ Delta Roll Regel
							</button>
							<button
								onclick={() => (chatInput = 'Halbiere die Kontraktgröße, wenn der VIX über 25 liegt.')}
								class="rounded-full bg-slate-800/80 px-2.5 py-1 text-[10px] text-slate-400 hover:bg-slate-700 hover:text-white transition"
							>
								+ VIX Sizing Policy
							</button>
						</div>

						<!-- Chat Input Bar -->
						<div class="flex flex-shrink-0 items-center gap-2 pt-2 border-t border-slate-800">
							<input
								type="text"
								bind:value={chatInput}
								onkeydown={(e) => e.key === 'Enter' && sendMessage()}
								placeholder="Diskutiere oder gib Instruktionen (z.B. 'in Situation XY rollen')..."
								class="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
							/>
							<button
								onclick={sendMessage}
								disabled={isChatLoading}
								class="rounded-lg bg-sky-600 px-3 py-2 text-white hover:bg-sky-500 disabled:opacity-50 transition"
							>
								<Send class="h-3.5 w-3.5" />
							</button>
						</div>
					</div>

					<!-- Draggable Resizer Handle -->
					<div
						onpointerdown={startResizing}
						role="separator"
						aria-orientation="vertical"
						tabindex="0"
						title="Breite anpassen durch Ziehen"
						class="group relative flex h-full w-3 flex-shrink-0 cursor-col-resize items-center justify-center transition hover:bg-sky-500/10 {isDragging ? 'bg-sky-500/20' : ''}"
					>
						<div class="h-8 w-1 rounded-full bg-slate-700 transition group-hover:bg-sky-400 {isDragging ? 'bg-sky-400' : ''}"></div>
					</div>
				{:else}
					<!-- Collapsed Expand Button -->
					<div class="mr-3 flex flex-shrink-0 flex-col justify-start">
						<button
							onclick={() => (isChatOpen = true)}
							title="Agent Chat einblenden"
							class="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-300 shadow hover:bg-slate-800 hover:text-white transition"
						>
							<Bot class="h-4 w-4 text-sky-400" />
							<span>Agent Chat</span>
							<ChevronRight class="h-4 w-4 text-slate-400" />
						</button>
					</div>
				{/if}

				<!-- Right Column: Strategy Inspector & Analytics -->
				<div class="flex-1 flex h-full min-w-0 min-h-0 flex-col space-y-4 overflow-y-auto pr-1">
					<!-- Strategy Parameter Controls Card -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/70 p-4 shadow-xl">
						<div class="mb-3 flex items-center justify-between border-b border-slate-800 pb-2">
							<div class="flex items-center gap-2">
								<Sliders class="h-4 w-4 text-sky-400" />
								<h2 class="text-xs font-semibold uppercase tracking-wider text-slate-300">
									Strategie-Parameter
								</h2>
							</div>
							<button
								onclick={runActiveBacktest}
								disabled={isRunningBacktest}
								class="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50 transition shadow"
							>
								{#if isRunningBacktest}
									<RefreshCw class="h-3.5 w-3.5 animate-spin" />
									Berechne...
								{:else}
									<Play class="h-3.5 w-3.5" />
									Backtest Ausführen
								{/if}
							</button>
						</div>

						<div class="grid grid-cols-4 gap-3 text-xs">
							<div>
								<label class="block text-[10px] font-medium text-slate-400">Startkapital ($)</label>
								<input
									type="number"
									bind:value={initialCapital}
									class="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
								/>
							</div>
							<div>
								<label class="block text-[10px] font-medium text-slate-400">Target DTE</label>
								<input
									type="number"
									bind:value={targetDte}
									class="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
								/>
							</div>
							<div>
								<label class="block text-[10px] font-medium text-slate-400">Short Put Delta</label>
								<input
									type="number"
									step="0.05"
									bind:value={targetDelta}
									class="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
								/>
							</div>
							<div>
								<label class="block text-[10px] font-medium text-slate-400">Risk % Budget</label>
								<input
									type="number"
									step="0.005"
									bind:value={riskPct}
									class="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-200"
								/>
							</div>
						</div>

						<!-- Custom Policy Code Display -->
						{#if policyCode}
							<div class="mt-3 rounded-lg border border-slate-800 bg-slate-950 p-2.5">
								<div class="mb-1 flex items-center justify-between text-[10px] text-slate-400">
									<span class="font-medium text-sky-400">Aktive Composable Policy:</span>
									<button
										onclick={() => (policyCode = '')}
										class="text-rose-400 hover:underline text-[10px]"
									>
										Entfernen
									</button>
								</div>
								<pre class="overflow-x-auto text-[11px] font-mono text-emerald-400 max-h-28">{policyCode}</pre>
							</div>
						{/if}
					</div>

					<!-- Metrics Cards -->
					{#if backtestMetrics}
						<div class="grid grid-cols-5 gap-3">
							<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-center">
								<div class="text-[10px] uppercase font-medium text-slate-400">Sharpe Ratio</div>
								<div class="mt-1 text-lg font-bold text-sky-400">
									{backtestMetrics.sharpe_ratio?.toFixed(2) || '0.00'}
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-center">
								<div class="text-[10px] uppercase font-medium text-slate-400">CAGR</div>
								<div class="mt-1 text-lg font-bold text-emerald-400">
									{backtestMetrics.cagr?.toFixed(1) || '0.0'}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-center">
								<div class="text-[10px] uppercase font-medium text-slate-400">Max Drawdown</div>
								<div class="mt-1 text-lg font-bold text-rose-400">
									{backtestMetrics.max_drawdown_pct?.toFixed(1) || '0.0'}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-center">
								<div class="text-[10px] uppercase font-medium text-slate-400">Win Rate</div>
								<div class="mt-1 text-lg font-bold text-amber-400">
									{((backtestMetrics.win_rate || 0) * 100).toFixed(0)}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-3 text-center">
								<div class="text-[10px] uppercase font-medium text-slate-400">Trades</div>
								<div class="mt-1 text-lg font-bold text-slate-200">
									{backtestMetrics.total_trades || 0}
								</div>
							</div>
						</div>
					{/if}

					<!-- Trade Log Table -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/70 p-4 shadow-xl">
						<h3 class="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
							Trade Logs ({trades.length})
						</h3>
						<div class="max-h-56 overflow-y-auto">
							<table class="w-full text-left text-xs">
								<thead class="sticky top-0 bg-slate-900 text-[10px] uppercase text-slate-400 border-b border-slate-800">
									<tr>
										<th class="p-1.5">Trade ID</th>
										<th class="p-1.5">Entry</th>
										<th class="p-1.5">Exit</th>
										<th class="p-1.5">PnL ($)</th>
										<th class="p-1.5">Return</th>
										<th class="p-1.5">Grund</th>
									</tr>
								</thead>
								<tbody class="divide-y divide-slate-800/60 font-mono text-[11px]">
									{#each trades as t}
										<tr class="hover:bg-slate-800/40">
											<td class="p-1.5 text-slate-300">{t.id}</td>
											<td class="p-1.5 text-slate-400">{t.entry_date}</td>
											<td class="p-1.5 text-slate-400">{t.exit_date}</td>
											<td class="p-1.5 font-bold {t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
												${t.pnl?.toFixed(2)}
											</td>
											<td class="p-1.5 {t.return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
												{t.return_pct?.toFixed(1)}%
											</td>
											<td class="p-1.5 text-slate-400">{t.exit_reason}</td>
										</tr>
									{/each}
									{#if trades.length === 0}
										<tr>
											<td colspan="6" class="p-4 text-center text-slate-500 italic">
												Noch keine Trades simuliert. Klicke auf 'Backtest Ausführen'.
											</td>
										</tr>
									{/if}
								</tbody>
							</table>
						</div>
					</div>
				</div>
			</div>
		{:else if activeTab === 'lab'}
			<!-- Tab 2: Autonomous Research Lab -->
			<div class="h-full flex flex-col space-y-4 max-w-5xl mx-auto">
				<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl">
					<div class="flex items-center gap-2 border-b border-slate-800 pb-3 mb-4">
						<Sparkles class="h-5 w-5 text-sky-400" />
						<div>
							<h2 class="text-sm font-bold text-white">Autonomes Forschungs-Labor</h2>
							<p class="text-xs text-slate-400">
								Der Agent formuliert Hypothesen, mutiert Parameter/Regeln, läuft durch den Stresstest-Gauntlet und reflektiert.
							</p>
						</div>
					</div>

					<div class="grid grid-cols-12 gap-4 items-end">
						<div class="col-span-8">
							<label class="block text-xs font-medium text-slate-300">Forschungs-Ziel / Hypothesen-Fokus</label>
							<input
								type="text"
								bind:value={researchGoal}
								placeholder="z.B. Optimiere SPX Put Spreads für Sharpe > 1.3 und MaxDD < 10%"
								class="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
							/>
						</div>
						<div class="col-span-2">
							<label class="block text-xs font-medium text-slate-300">Max Iterationen</label>
							<input
								type="number"
								min="1"
								max="10"
								bind:value={maxIterations}
								class="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
							/>
						</div>
						<div class="col-span-2">
							<button
								onclick={startSweepWebSocket}
								disabled={isSweeping}
								class="w-full rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50 transition shadow"
							>
								{#if isSweeping}
									<RefreshCw class="h-3.5 w-3.5 animate-spin mx-auto" />
								{:else}
									Forschung Starten
								{/if}
							</button>
						</div>
					</div>

					<!-- Live WebSocket Progress Bar -->
					<div class="mt-4 rounded-lg bg-slate-950 p-3 border border-slate-800">
						<div class="flex items-center justify-between text-xs mb-1.5">
							<span class="font-medium text-slate-400">Live Status:</span>
							<span class="text-sky-400 font-mono text-[11px]">{sweepStatus}</span>
						</div>
						<div class="h-1.5 w-full bg-slate-800 rounded-full overflow-hidden">
							<div class="h-full bg-sky-500 transition-all duration-300 {isSweeping ? 'w-2/3 animate-pulse' : 'w-full'}"></div>
						</div>
					</div>
				</div>

				<!-- Research Results Lineage -->
				<div class="flex-1 rounded-xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl overflow-y-auto">
					<h3 class="text-xs font-bold uppercase tracking-wider text-slate-300 mb-3 flex items-center gap-2">
						<GitBranch class="h-4 w-4 text-emerald-400" />
						Forschungs-Ergebnisse & Mutations-Stammbaum
					</h3>

					<div class="space-y-3">
						{#each sweepResults as r}
							<div class="rounded-xl border border-slate-800 bg-slate-950/80 p-4 transition hover:border-slate-700">
								<div class="flex items-center justify-between mb-2">
									<div class="flex items-center gap-2">
										<span class="rounded bg-sky-500/20 px-2 py-0.5 text-[10px] font-bold text-sky-400">
											Gen {r.iteration}
										</span>
										<h4 class="text-xs font-semibold text-white">{r.hypothesis}</h4>
									</div>
									<span class="rounded px-2 py-0.5 text-[10px] font-bold {r.verdict === 'PROMISING' ? 'bg-emerald-500/20 text-emerald-400' : 'bg-slate-800 text-slate-400'}">
										{r.verdict}
									</span>
								</div>
								<p class="text-[11px] text-slate-400 italic mb-3">"{r.rationale}"</p>
								<div class="grid grid-cols-4 gap-2 text-center text-xs border-t border-slate-800/80 pt-2 font-mono">
									<div>
										<span class="text-[10px] text-slate-500 block">Sharpe</span>
										<span class="font-bold text-sky-400">{r.sharpe_ratio?.toFixed(2)}</span>
									</div>
									<div>
										<span class="text-[10px] text-slate-500 block">CAGR</span>
										<span class="font-bold text-emerald-400">{r.cagr?.toFixed(1)}%</span>
									</div>
									<div>
										<span class="text-[10px] text-slate-500 block">MaxDD</span>
										<span class="font-bold text-rose-400">{r.max_drawdown_pct?.toFixed(1)}%</span>
									</div>
									<div>
										<span class="text-[10px] text-slate-500 block">Win Rate</span>
										<span class="font-bold text-amber-400">{((r.win_rate || 0) * 100).toFixed(0)}%</span>
									</div>
								</div>
							</div>
						{/each}
						{#if sweepResults.length === 0}
							<div class="py-12 text-center text-slate-500 italic text-xs">
								Noch kein Forschungs-Run gestartet. Klicke auf 'Forschung Starten'.
							</div>
						{/if}
					</div>
				</div>
			</div>
		{:else if activeTab === 'experiments'}
			<!-- Tab 3: Leaderboard & Top Picks -->
			<div class="h-full flex flex-col space-y-4 max-w-5xl mx-auto">
				<div class="flex items-center justify-between border-b border-slate-800 pb-3">
					<div>
						<h2 class="text-sm font-bold text-white">Strategie-Leaderboard (SQLite Store)</h2>
						<p class="text-xs text-slate-400">Alle vom Agenten erprobten Hypothesen und Parameter-Sätze</p>
					</div>
					<div class="flex items-center gap-2">
						<span class="text-xs text-slate-400">Sortieren nach:</span>
						<select
							bind:value={selectedSort}
							onchange={loadTopExperiments}
							class="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white"
						>
							<option value="sharpe_ratio">Sharpe Ratio</option>
							<option value="cagr">CAGR (%)</option>
							<option value="max_drawdown_pct">Niedrigster MaxDD</option>
							<option value="win_rate">Win Rate (%)</option>
						</select>
					</div>
				</div>

				<div class="flex-1 overflow-y-auto rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
					<table class="w-full text-left text-xs">
						<thead class="sticky top-0 bg-slate-900 text-[10px] uppercase text-slate-400 border-b border-slate-800">
							<tr>
								<th class="p-2">Hypothese</th>
								<th class="p-2">Generation</th>
								<th class="p-2">Sharpe</th>
								<th class="p-2">CAGR</th>
								<th class="p-2">Max DD</th>
								<th class="p-2">Win Rate</th>
								<th class="p-2 text-right">Aktion</th>
							</tr>
						</thead>
						<tbody class="divide-y divide-slate-800 font-mono text-[11px]">
							{#each topExperiments as exp}
								<tr class="hover:bg-slate-800/40">
									<td class="p-2 font-sans font-medium text-slate-200">{exp.hypothesis_text}</td>
									<td class="p-2 text-slate-400">Gen {exp.generation}</td>
									<td class="p-2 font-bold text-sky-400">{exp.sharpe_ratio?.toFixed(2)}</td>
									<td class="p-2 text-emerald-400">{exp.cagr?.toFixed(1)}%</td>
									<td class="p-2 text-rose-400">{exp.max_drawdown_pct?.toFixed(1)}%</td>
									<td class="p-2 text-amber-400">{((exp.win_rate || 0) * 100).toFixed(0)}%</td>
									<td class="p-2 text-right">
										<button
											onclick={() => {
												if (exp.policy_code) policyCode = exp.policy_code;
												activeTab = 'copilot';
											}}
											class="rounded bg-sky-600/30 px-2.5 py-1 text-[10px] text-sky-400 hover:bg-sky-600 hover:text-white transition font-sans"
										>
											Laden
										</button>
									</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</div>
		{/if}
	</main>
</div>
