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
		ChevronRight,
		Plus,
		Trash2,
		Check,
		CircleAlert,
		Calendar,
		DollarSign,
		X,
		Undo2,
		Database,
		Upload,
		HardDrive,
		FileSpreadsheet,
		Zap,
		Bookmark,
		Save,
		Compass,
		Target,
		Settings2,
		ArrowRight,
		History,
		Info,
		Download,
		RotateCw,
		Trophy,
		Scale,
		ChevronDown,
		ChevronUp,
		Copy,
		Clock,
		Filter
	} from '@lucide/svelte';

	// Navigation Tabs
	let activeTab = $state<'studio' | 'lab' | 'experiments' | 'knowledge' | 'data'>('studio');


	// Resizable & Collapsible Agent Co-Pilot Panel
	let isChatOpen = $state(true);
	let chatWidth = $state(440);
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

	// Strategy Presets
	type PresetKey = 'BULL_PUT_SPREAD' | 'BEAR_CALL_SPREAD' | 'IRON_CONDOR' | 'STRANGLE' | 'NAKED_PUT' | 'CUSTOM';
	let selectedPreset = $state<PresetKey>('BULL_PUT_SPREAD');

	// Custom Saved Strategies
	let savedStrategies = $state<Record<string, any>>({});
	let selectedSavedStrategy = $state<string>('');
	let isSaveModalOpen = $state(false);
	let newStrategyName = $state('');
	let isSavingStrategy = $state(false);
	let saveFeedbackMessage = $state<string | null>(null);

	// Rolling Strategy State
	let useRolling = $state(false);
	let rollTrigger = $state<'DTE' | 'PROFIT' | 'LOSS' | 'UNDERLYING_TOUCH' | 'DELTA' | 'CUSTOM'>('DTE');
	let rollTriggerVal = $state<number>(21);
	let rollTriggerRule = $state<string>('');
	let rollAction = $state<'RECENTER' | 'ROLL_OUT' | 'ROLL_CREDIT'>('RECENTER');
	let rollKeepExpiration = $state(false);
	let overrideRollDte = $state(false);
	let rollTargetDte = $state<number>(45);
	let overrideRollDelta = $state(false);
	let rollTargetDelta = $state<number>(0.30);
	let useMaxDeltaGuardrail = $state(false);
	let rollMaxDelta = $state<number>(0.35);
	let useMaxTargetDteLimit = $state(false);
	let rollMaxTargetDte = $state<number>(14);
	let useMinRollPremium = $state(false);
	let rollMinPremium = $state<number>(0.00);
	let additionalRollRules = $state<any[]>([]);

	// Optional Rebalancing State (disabled by default, opt-in)
	let rebalanceEnabled = $state(false);
	let rebalanceTriggerMode = $state<'CALENDAR' | 'DRIFT' | 'CALENDAR_OR_DRIFT'>('CALENDAR');
	let rebalanceFrequency = $state<'WEEKLY' | 'MONTHLY' | 'QUARTERLY' | 'YEARLY'>('MONTHLY');
	let rebalanceDriftThresholdPct = $state<number | null>(null);
	let rebalanceScaleOpenOptions = $state(false);
	let rebalanceMinDteForScaleUp = $state<number>(7);
	let showRebalanceEvents = $state(false);

	function buildRebalancePayload(): any | undefined {
		if (!rebalanceEnabled) return undefined;
		const driftVal =
			rebalanceDriftThresholdPct !== null && rebalanceDriftThresholdPct !== undefined && !Number.isNaN(Number(rebalanceDriftThresholdPct)) && Number(rebalanceDriftThresholdPct) > 0
				? Number(rebalanceDriftThresholdPct) / 100.0
				: rebalanceTriggerMode === 'DRIFT' || rebalanceTriggerMode === 'CALENDAR_OR_DRIFT'
					? 0.10
					: null;
		return {
			enabled: true,
			trigger_mode: rebalanceTriggerMode,
			frequency: rebalanceFrequency,
			drift_threshold_pct: driftVal,
			scale_open_options: rebalanceScaleOpenOptions,
			min_dte_for_scale_up: Math.max(0, Math.round(Number(rebalanceMinDteForScaleUp) || 0))
		};
	}

	function buildPrimaryRollRule(): any {
		const rule: any = {
			trigger_event: rollTrigger,
			roll_action: rollAction,
			keep_expiration: rollKeepExpiration
		};
		if (rollTrigger === 'CUSTOM') {
			rule.trigger_rule = rollTriggerRule.trim() || undefined;
		} else if (rollTrigger === 'PROFIT' || rollTrigger === 'LOSS') {
			rule.trigger_value = Number(rollTriggerVal) / 100.0;
		} else if (rollTrigger === 'DTE' || rollTrigger === 'DELTA') {
			rule.trigger_value = Number(rollTriggerVal);
		}
		if (!rollKeepExpiration && overrideRollDte) {
			rule.target_dte = Number(rollTargetDte);
		}
		if (overrideRollDelta && (rollAction === 'RECENTER' || rollAction === 'ROLL_CREDIT')) {
			rule.target_delta = Number(rollTargetDelta);
		}
		if (rollAction === 'ROLL_CREDIT') {
			if (useMaxDeltaGuardrail) rule.max_roll_delta = Number(rollMaxDelta);
			if (useMaxTargetDteLimit) rule.max_target_dte = Number(rollMaxTargetDte);
		}
		if (useMinRollPremium) {
			rule.min_roll_premium = Number(rollMinPremium);
		}
		return rule;
	}

	function buildRollRules(): any[] {
		if (!useRolling || isUnderlyingStrategy) return [];
		return [buildPrimaryRollRule(), ...additionalRollRules.map((r) => ({ ...r }))];
	}

	function appendCurrentRuleAsAdditional() {
		additionalRollRules = [...additionalRollRules, buildPrimaryRollRule()];
	}

	function removeAdditionalRollRule(idx: number) {
		additionalRollRules = additionalRollRules.filter((_, i) => i !== idx);
	}

	function applyRollRulesFromConfig(rollRules: any[]) {
		if (rollRules && Array.isArray(rollRules) && rollRules.length > 0) {
			const r = rollRules[0];
			useRolling = true;
			rollTrigger = r.trigger_event || 'DTE';
			rollAction = r.roll_action || 'RECENTER';
			rollKeepExpiration = Boolean(r.keep_expiration);

			if (rollTrigger === 'PROFIT' || rollTrigger === 'LOSS') {
				rollTriggerVal = r.trigger_value !== undefined && r.trigger_value !== null ? Math.round(r.trigger_value * 100) : (rollTrigger === 'PROFIT' ? 50 : 200);
			} else if (rollTrigger === 'DTE') {
				rollTriggerVal = r.trigger_value ?? 21;
			} else if (rollTrigger === 'DELTA') {
				rollTriggerVal = r.trigger_value ?? 0.35;
			} else if (rollTrigger === 'CUSTOM') {
				rollTriggerRule = r.trigger_rule || '';
			}

			overrideRollDte = r.target_dte !== undefined && r.target_dte !== null;
			if (r.target_dte) rollTargetDte = r.target_dte;

			overrideRollDelta = r.target_delta !== undefined && r.target_delta !== null;
			if (r.target_delta) rollTargetDelta = r.target_delta;

			useMaxDeltaGuardrail = r.max_roll_delta !== undefined && r.max_roll_delta !== null;
			if (r.max_roll_delta) rollMaxDelta = r.max_roll_delta;

			useMaxTargetDteLimit = r.max_target_dte !== undefined && r.max_target_dte !== null;
			if (r.max_target_dte) rollMaxTargetDte = r.max_target_dte;

			useMinRollPremium = r.min_roll_premium !== undefined && r.min_roll_premium !== null;
			if (r.min_roll_premium !== undefined && r.min_roll_premium !== null) rollMinPremium = r.min_roll_premium;

			additionalRollRules = rollRules.slice(1).map((item) => ({ ...item }));
		} else {
			useRolling = false;
			rollTriggerRule = '';
			additionalRollRules = [];
		}
	}

	// Option Legs Definition
	interface OptionLeg {
		action: 'BUY' | 'SELL';
		option_type: 'C' | 'P' | 'UNDERLYING';
		mode?: 'DELTA' | 'OFFSET';
		target_delta?: number;
		strike_offset?: number;
		target_dte?: number | null;
		contracts: number;
	}

	let legs = $state<OptionLeg[]>([
		{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
		{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 30, contracts: 1 }
	]);

	let isUnderlyingStrategy = $derived(
		legs.length > 0 && legs.every((l) => l.option_type === 'UNDERLYING')
	);

	function switchToUnderlyingMode(action: 'BUY' | 'SELL' = 'BUY') {
		legs = [{ action, option_type: 'UNDERLYING', target_dte: null, contracts: 1 }];
		profitTargetPct = null;
		stopLossPct = null;
		dteLimit = null;
		minEntryPremium = null;
		useRolling = false;
		selectedPreset = 'CUSTOM';
	}

	async function loadSavedStrategies() {
		try {
			const res = await fetch('/api/strategies/saved');
			if (res.ok) {
				const data = await res.json();
				savedStrategies = data || {};
			}
		} catch (e) {
			console.warn('Could not load saved strategies from backend:', e);
		}
	}

	let strategyToSaveOverride = $state<any>(null);

	function openSaveModalForConfig(config: any, defaultName?: string) {
		strategyToSaveOverride = config;
		newStrategyName = defaultName || '';
		isSaveModalOpen = true;
	}

	const DEFAULT_SYMBOLS = [
		{ code: 'SPX', label: 'SPX (S&P 500 Index)' },
		{ code: 'QQQ', label: 'QQQ (Nasdaq 100)' },
		{ code: 'SPY', label: 'SPY (S&P 500 ETF)' },
		{ code: 'NDX', label: 'NDX (Nasdaq 100 Index)' },
		{ code: 'RUT', label: 'RUT (Russell 2000)' }
	];

	function inferSymbolFromConfig(cfg: any): string | null {
		if (!cfg || typeof cfg !== 'object') return null;
		if (typeof cfg.symbol === 'string' && cfg.symbol.trim()) {
			return cfg.symbol.trim().toUpperCase();
		}
		if (typeof cfg.options_dir === 'string' && cfg.options_dir.trim()) {
			const parts = cfg.options_dir.replace(/\\/g, '/').split('/').filter((p: string) => p && p !== 'parquet');
			if (parts.length > 0) return parts[parts.length - 1].toUpperCase();
		}
		return null;
	}

	function serializeLegsForConfig(rawLegs: any[]): any[] {
		return (rawLegs || []).map((leg, idx) => {
			if (leg.option_type === 'UNDERLYING') {
				return {
					action: leg.action || 'BUY',
					option_type: 'UNDERLYING',
					target_dte: null,
					target_delta: null,
					strike_offset: null,
					contracts: Math.max(1, Number(leg.contracts ?? 1))
				};
			}
			const obj: any = {
				action: leg.action || 'BUY',
				option_type: leg.option_type || 'P',
				target_dte: Number(leg.target_dte ?? 30),
				contracts: Math.max(1, Number(leg.contracts ?? 1))
			};
			if (idx === 0 || leg.mode === 'DELTA' || leg.strike_offset === undefined || leg.strike_offset === null) {
				obj.target_delta = Number(leg.target_delta ?? 0.20);
				obj.strike_offset = null;
			} else {
				obj.strike_offset = Number(leg.strike_offset);
				obj.target_delta = null;
			}
			return obj;
		});
	}

	function parseOptionalFloat(v: any): number | null {
		if (v === '' || v === null || v === undefined) return null;
		const n = Number(v);
		return Number.isFinite(n) ? n : null;
	}

	function parseOptionalInt(v: any): number | null {
		if (v === '' || v === null || v === undefined) return null;
		const n = Math.trunc(Number(v));
		return Number.isFinite(n) && n >= 1 ? n : null;
	}

	function serializeStudioEntryFilters() {
		return {
			weekdays: $state.snapshot(weekdays),
			min_underlying_price: parseOptionalFloat(minUnderlyingPrice),
			sma_period: Math.max(1, Number(smaPeriod) || 50),
			atr_period: Math.max(1, Number(atrPeriod) || 14),
			distance_to_sma_atr_min: parseOptionalFloat(distanceToSmaAtrMin),
			distance_to_sma_atr_max: parseOptionalFloat(distanceToSmaAtrMax),
			min_entry_premium: isUnderlyingStrategy ? null : parseOptionalFloat(minEntryPremium),
			custom_entry_rules: customEntryRulesText.split('\n').map((s) => s.trim()).filter(Boolean),
			min_days_between_entries: parseOptionalInt(minDaysBetweenEntries),
			max_entries_per_week: parseOptionalInt(maxEntriesPerWeek),
			max_entries_per_month: parseOptionalInt(maxEntriesPerMonth),
			cooldown_after_exit_days: parseOptionalInt(cooldownAfterExitDays),
			cooldown_after_loss_days: parseOptionalInt(cooldownAfterLossDays),
			require_signal_reset: Boolean(requireSignalReset),
			min_spot_move_pct_since_last_entry: parseOptionalFloat(minSpotMovePctSinceLastEntry)
		};
	}

	function serializeStudioExitRules() {
		return {
			profit_target_pct: parseOptionalFloat(profitTargetPct),
			stop_loss_pct: parseOptionalFloat(stopLossPct),
			dte_limit: isUnderlyingStrategy || dteLimit === null || dteLimit === undefined ? null : Math.max(0, Number(dteLimit)),
			custom_exit_rules: customExitRulesText.split('\n').map((s) => s.trim()).filter(Boolean)
		};
	}

	// Composite / Sub-Strategies State (Single-Source-of-Truth Editor Binding)
	interface SubStrategySlot {
		id: string;
		name: string;
		source_run_id: number | null;
		allocation_pct: number;
		max_margin_usage_pct: number | null;
		activation_rules_text: string;
		force_exit_on_deactivate: boolean;
		legs: any[];
		entry_filters: any;
		exit_rules: any;
		roll_rules: any[];
		sizing_mode: 'RISK_PCT' | 'STATIC';
		risk_pct: number;
		fixed_contracts: number;
		policy_code?: string;
	}

	let subStrategies = $state<SubStrategySlot[]>([]);
	let activeSubStrategyIndex = $state<number>(0);
	let addSubStrategySelectValue = $state<string>('');
	let slotTemplateSelectValue = $state<string>('');
	let slotAllocInput = $state<string>('100');
	let slotMarginInput = $state<string>('');

	function syncSlotInputBuffers(idx: number = activeSubStrategyIndex) {
		const slot = subStrategies[idx];
		if (!slot) {
			slotAllocInput = '100';
			slotMarginInput = '';
			return;
		}
		slotAllocInput = String(Math.round((slot.allocation_pct ?? 0.5) * 100));
		slotMarginInput =
			slot.max_margin_usage_pct !== null && slot.max_margin_usage_pct !== undefined
				? String(Math.round(slot.max_margin_usage_pct * 100))
				: '';
	}

	function handleSlotAllocInput(rawVal: string) {
		slotAllocInput = rawVal;
		const cleaned = rawVal.replace(',', '.').trim();
		if (cleaned === '') return;
		const num = Number(cleaned);
		if (!Number.isNaN(num) && num > 0 && subStrategies[activeSubStrategyIndex]) {
			const clamped = Math.max(1, Math.min(100, num));
			subStrategies[activeSubStrategyIndex].allocation_pct = Number((clamped / 100).toFixed(4));
		}
	}

	function commitSlotAllocInput() {
		const slot = subStrategies[activeSubStrategyIndex];
		if (!slot) return;
		const cleaned = slotAllocInput.replace(',', '.').trim();
		const num = Number(cleaned);
		if (cleaned === '' || Number.isNaN(num) || num <= 0) {
			slotAllocInput = String(Math.round((slot.allocation_pct ?? 0.5) * 100));
			return;
		}
		const clamped = Math.max(1, Math.min(100, Math.round(num)));
		slot.allocation_pct = Number((clamped / 100).toFixed(4));
		slotAllocInput = String(clamped);
	}

	function handleSlotMarginInput(rawVal: string) {
		slotMarginInput = rawVal;
		const cleaned = rawVal.replace(',', '.').trim();
		if (!subStrategies[activeSubStrategyIndex]) return;
		if (cleaned === '') {
			subStrategies[activeSubStrategyIndex].max_margin_usage_pct = null;
			return;
		}
		const num = Number(cleaned);
		if (!Number.isNaN(num) && num > 0) {
			const clamped = Math.max(1, Math.min(100, num));
			subStrategies[activeSubStrategyIndex].max_margin_usage_pct = Number((clamped / 100).toFixed(4));
		}
	}

	function commitSlotMarginInput() {
		const slot = subStrategies[activeSubStrategyIndex];
		if (!slot) return;
		const cleaned = slotMarginInput.replace(',', '.').trim();
		if (cleaned === '') {
			slot.max_margin_usage_pct = null;
			slotMarginInput = '';
			return;
		}
		const num = Number(cleaned);
		if (Number.isNaN(num) || num <= 0) {
			slotMarginInput =
				slot.max_margin_usage_pct !== null && slot.max_margin_usage_pct !== undefined
					? String(Math.round(slot.max_margin_usage_pct * 100))
					: '';
			return;
		}
		const clamped = Math.max(1, Math.min(100, Math.round(num)));
		slot.max_margin_usage_pct = Number((clamped / 100).toFixed(4));
		slotMarginInput = String(clamped);
	}

	function appendRegimeRule(rule: string) {
		const slot = subStrategies[activeSubStrategyIndex];
		if (!slot) return;
		const cur = (slot.activation_rules_text || '').trim();
		if (cur.split('\n').map((l) => l.trim()).includes(rule)) return;
		slot.activation_rules_text = cur ? `${cur}\n${rule}` : rule;
	}

	function captureCurrentEditorAsSlot(
		existing?: Partial<SubStrategySlot>,
		fallbackIdx: number = 0
	): SubStrategySlot {
		const defaultName =
			existing?.name ||
			selectedSavedStrategy ||
			(selectedPreset !== 'CUSTOM' ? selectedPreset.replace(/_/g, ' ') : `Strategie ${fallbackIdx + 1}`);
		return {
			id: existing?.id || `sub_${fallbackIdx + 1}`,
			name: defaultName,
			source_run_id: existing?.source_run_id ?? null,
			allocation_pct: existing?.allocation_pct ?? 1.0,
			max_margin_usage_pct: existing?.max_margin_usage_pct ?? null,
			activation_rules_text: existing?.activation_rules_text ?? '',
			force_exit_on_deactivate: Boolean(existing?.force_exit_on_deactivate),
			legs: serializeLegsForConfig(legs),
			entry_filters: serializeStudioEntryFilters(),
			exit_rules: serializeStudioExitRules(),
			roll_rules: buildRollRules(),
			sizing_mode: sizingMode,
			risk_pct: riskPct,
			fixed_contracts: fixedContracts,
			policy_code: policyCode.trim() ? policyCode.trim() : undefined
		};
	}

	function defaultEntryFilters() {
		return {
			weekdays: [0, 1, 2, 3, 4],
			min_underlying_price: null,
			sma_period: 50,
			atr_period: 14,
			distance_to_sma_atr_min: null,
			distance_to_sma_atr_max: null,
			min_entry_premium: null,
			custom_entry_rules: [],
			min_days_between_entries: null,
			max_entries_per_week: null,
			max_entries_per_month: null,
			cooldown_after_exit_days: null,
			cooldown_after_loss_days: null,
			require_signal_reset: false,
			min_spot_move_pct_since_last_entry: null
		};
	}

	function defaultExitRules() {
		return {
			profit_target_pct: 0.50,
			stop_loss_pct: 2.00,
			dte_limit: 2,
			custom_exit_rules: []
		};
	}

	function normalizeSubStrategyObject(raw: any, idx: number, parentCfg?: any): SubStrategySlot {
		const actRules = Array.isArray(raw?.activation_rules)
			? raw.activation_rules.join('\n')
			: typeof raw?.activation_rules_text === 'string'
				? raw.activation_rules_text
				: '';
		const srcRunId = raw?.source_run_id !== undefined && raw?.source_run_id !== null ? Number(raw.source_run_id) : null;
		const srcExp =
			srcRunId !== null && (!Array.isArray(raw?.legs) || raw.legs.length === 0)
				? topExperiments.find((e) => Number(e.run_id) === srcRunId)?.config
				: null;

		const rawLegs =
			Array.isArray(raw?.legs) && raw.legs.length > 0
				? raw.legs
				: Array.isArray(srcExp?.legs) && srcExp.legs.length > 0
					? srcExp.legs
					: Array.isArray(parentCfg?.legs) && parentCfg.legs.length > 0
						? parentCfg.legs
						: legs;

		const rawEntryFilters =
			raw?.entry_filters && typeof raw.entry_filters === 'object'
				? raw.entry_filters
				: srcExp?.entry_filters || parentCfg?.entry_filters || (parentCfg ? defaultEntryFilters() : serializeStudioEntryFilters());

		const rawExitRules =
			raw?.exit_rules && typeof raw.exit_rules === 'object'
				? raw.exit_rules
				: srcExp?.exit_rules || parentCfg?.exit_rules || (parentCfg ? defaultExitRules() : serializeStudioExitRules());

		const rawRollRules = Array.isArray(raw?.roll_rules)
			? raw.roll_rules
			: Array.isArray(srcExp?.roll_rules)
				? srcExp.roll_rules
				: [];

		const resolvedSizingMode =
			raw?.sizing_mode === 'STATIC' || raw?.sizing_mode === 'RISK_PCT'
				? raw.sizing_mode
				: srcExp?.sizing_mode === 'STATIC' || srcExp?.sizing_mode === 'RISK_PCT'
					? srcExp.sizing_mode
					: parentCfg?.sizing_mode === 'STATIC' || parentCfg?.sizing_mode === 'RISK_PCT'
						? parentCfg.sizing_mode
						: sizingMode;

		const resolvedRiskPct =
			raw?.risk_pct !== undefined && raw?.risk_pct !== null
				? Number(raw.risk_pct)
				: srcExp?.risk_pct !== undefined && srcExp?.risk_pct !== null
					? Number(srcExp.risk_pct)
					: parentCfg?.risk_pct !== undefined && parentCfg?.risk_pct !== null
						? Number(parentCfg.risk_pct)
						: riskPct;

		const resolvedFixedContracts =
			raw?.fixed_contracts !== undefined && raw?.fixed_contracts !== null
				? Number(raw.fixed_contracts)
				: srcExp?.fixed_contracts !== undefined && srcExp?.fixed_contracts !== null
					? Number(srcExp.fixed_contracts)
					: parentCfg?.fixed_contracts !== undefined && parentCfg?.fixed_contracts !== null
						? Number(parentCfg.fixed_contracts)
						: rawLegs[0]?.contracts
							? Number(rawLegs[0].contracts) || 1
							: 1;

		return {
			id: String(raw?.id || `sub_${idx + 1}`),
			name: String(raw?.name || `Strategie ${idx + 1}`),
			source_run_id: srcRunId,
			allocation_pct: raw?.allocation_pct !== undefined && raw?.allocation_pct !== null ? Number(raw.allocation_pct) : 0.5,
			max_margin_usage_pct:
				raw?.max_margin_usage_pct !== undefined && raw?.max_margin_usage_pct !== null
					? Number(raw.max_margin_usage_pct)
					: null,
			activation_rules_text: actRules,
			force_exit_on_deactivate: Boolean(raw?.force_exit_on_deactivate),
			legs: serializeLegsForConfig(rawLegs),
			entry_filters: { ...rawEntryFilters },
			exit_rules: { ...rawExitRules },
			roll_rules: rawRollRules.map((r: any) => ({ ...r })),
			sizing_mode: resolvedSizingMode,
			risk_pct: resolvedRiskPct,
			fixed_contracts: resolvedFixedContracts,
			policy_code: raw?.policy_code || srcExp?.policy_code || undefined
		};
	}

	function syncActiveEditorToSlot() {
		if (subStrategies.length === 0) return;
		const idx = Math.max(0, Math.min(activeSubStrategyIndex, subStrategies.length - 1));
		const cur = subStrategies[idx];
		subStrategies[idx] = captureCurrentEditorAsSlot(cur, idx);
	}

	function loadSlotIntoEditor(idx: number) {
		if (idx < 0 || idx >= subStrategies.length) return;
		const slot = subStrategies[idx];
		applyConfigObjectToStudio(
			{
				legs: slot.legs,
				entry_filters: slot.entry_filters,
				exit_rules: slot.exit_rules,
				roll_rules: slot.roll_rules,
				sizing_mode: slot.sizing_mode,
				risk_pct: slot.risk_pct,
				fixed_contracts: slot.fixed_contracts
			},
			{ resetMissingAdvanced: true, preserveSubStrategies: true }
		);
		policyCode = slot.policy_code || '';
		if (policyCode) {
			showPolicyEditor = true;
			validatePolicyCode();
		} else {
			policyValidationStatus = null;
		}
		syncSlotInputBuffers(idx);
	}

	function selectSubStrategyTab(idx: number) {
		if (idx === activeSubStrategyIndex || idx < 0 || idx >= subStrategies.length) return;
		syncActiveEditorToSlot();
		activeSubStrategyIndex = idx;
		loadSlotIntoEditor(idx);
	}

	function buildPresetSlotConfig(preset: string): Partial<SubStrategySlot> {
		let presetLegs: OptionLeg[] = [];
		let tp: number | null = 0.50;
		let sl: number | null = 2.00;
		let dteExit: number | null = 2;
		let label = preset.replace(/_/g, ' ');
		if (preset === 'BULL_PUT_SPREAD') {
			label = 'Bull Put Spread';
			presetLegs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
				{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 30, contracts: 1 }
			];
		} else if (preset === 'BEAR_CALL_SPREAD') {
			label = 'Bear Call Spread';
			presetLegs = [
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
				{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 30, contracts: 1 }
			];
		} else if (preset === 'IRON_CONDOR') {
			label = 'Iron Condor';
			presetLegs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
				{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 45, contracts: 1 },
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
				{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 45, contracts: 1 }
			];
		} else if (preset === 'STRANGLE') {
			label = 'Short Strangle';
			presetLegs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 },
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 }
			];
			sl = 2.50;
		} else if (preset === 'LONG_PUT_HEDGE') {
			label = 'Long Put Tail-Hedge';
			presetLegs = [
				{ action: 'BUY', option_type: 'P', mode: 'DELTA', target_delta: 0.05, target_dte: 60, contracts: 1 }
			];
			tp = 1.50;
			sl = 0.50;
			dteExit = 14;
		} else if (preset === 'UNDERLYING') {
			label = 'Underlying (Buy & Hold)';
			presetLegs = [
				{ action: 'BUY', option_type: 'UNDERLYING', target_dte: null, contracts: 1 }
			];
			tp = null;
			sl = null;
			dteExit = null;
		} else {
			label = 'Naked Put';
			presetLegs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 }
			];
			sl = 2.50;
		}
		return {
			name: label,
			legs: serializeLegsForConfig(presetLegs),
			entry_filters: serializeStudioEntryFilters(),
			exit_rules: { profit_target_pct: tp, stop_loss_pct: sl, dte_limit: dteExit, custom_exit_rules: [] },
			roll_rules: [],
			sizing_mode: sizingMode,
			risk_pct: riskPct,
			fixed_contracts: fixedContracts
		};
	}

	function resolveTemplateSource(sourceSpec: string): Partial<SubStrategySlot> {
		if (!sourceSpec || sourceSpec === 'DUPLICATE' || sourceSpec === 'CURRENT') {
			return {
				name: `Strategie ${subStrategies.length + 1}`,
				legs: serializeLegsForConfig(legs),
				entry_filters: serializeStudioEntryFilters(),
				exit_rules: serializeStudioExitRules(),
				roll_rules: buildRollRules(),
				sizing_mode: sizingMode,
				risk_pct: riskPct,
				fixed_contracts: fixedContracts,
				policy_code: policyCode.trim() ? policyCode.trim() : undefined
			};
		}
		if (sourceSpec.startsWith('PRESET:')) {
			return buildPresetSlotConfig(sourceSpec.replace('PRESET:', ''));
		}
		if (sourceSpec.startsWith('SAVED:')) {
			const sName = sourceSpec.replace('SAVED:', '');
			const s = savedStrategies[sName];
			if (s) {
				return {
					name: sName,
					legs: serializeLegsForConfig(s.legs || legs),
					entry_filters: s.entry_filters || serializeStudioEntryFilters(),
					exit_rules: s.exit_rules || serializeStudioExitRules(),
					roll_rules: s.roll_rules || [],
					sizing_mode: s.sizing_mode || sizingMode,
					risk_pct: s.risk_pct ?? riskPct,
					fixed_contracts: s.fixed_contracts ?? fixedContracts,
					policy_code: s.policy_code || undefined
				};
			}
		}
		if (sourceSpec.startsWith('EXP:')) {
			const expId = sourceSpec.replace('EXP:', '');
			const exp = topExperiments.find((e) => String(e.run_id ?? e.id ?? e.hypothesis_id) === expId);
			if (exp && exp.config) {
				const c = exp.config;
				const firstSub = Array.isArray(c.sub_strategies) && c.sub_strategies.length > 0 ? c.sub_strategies[0] : null;
				const resolvedLegs = Array.isArray(c.legs) && c.legs.length > 0 ? c.legs : (firstSub?.legs || legs);
				return {
					name: (exp.hypothesis_text || `Run #${exp.run_id || exp.id}`).slice(0, 38),
					source_run_id: exp.run_id ? Number(exp.run_id) : null,
					legs: serializeLegsForConfig(resolvedLegs),
					entry_filters: (Array.isArray(c.legs) && c.legs.length > 0 ? c.entry_filters : firstSub?.entry_filters) || c.entry_filters || serializeStudioEntryFilters(),
					exit_rules: (Array.isArray(c.legs) && c.legs.length > 0 ? c.exit_rules : firstSub?.exit_rules) || c.exit_rules || serializeStudioExitRules(),
					roll_rules: (Array.isArray(c.legs) && c.legs.length > 0 ? c.roll_rules : firstSub?.roll_rules) || c.roll_rules || [],
					sizing_mode: firstSub?.sizing_mode || c.sizing_mode || sizingMode,
					risk_pct: firstSub?.risk_pct ?? c.risk_pct ?? riskPct,
					fixed_contracts: firstSub?.fixed_contracts ?? c.fixed_contracts ?? fixedContracts,
					policy_code: firstSub?.policy_code || exp.policy_code || c.policy_code || undefined
				};
			}
		}
		return buildPresetSlotConfig('BEAR_CALL_SPREAD');
	}

	function addSubStrategyFromSource(sourceSpec: string = 'PRESET:BEAR_CALL_SPREAD') {
		if (subStrategies.length === 0) {
			const firstSlot = captureCurrentEditorAsSlot({ id: 'sub_1', allocation_pct: 0.6 }, 0);
			const secondPartial = resolveTemplateSource(sourceSpec);
			const secondSlot = normalizeSubStrategyObject(
				{
					...secondPartial,
					id: 'sub_2',
					allocation_pct: 0.4
				},
				1
			);
			subStrategies = [firstSlot, secondSlot];
			activeSubStrategyIndex = 1;
			loadSlotIntoEditor(1);
		} else {
			syncActiveEditorToSlot();
			const nextIdx = subStrategies.length;
			const nextId = `sub_${Date.now().toString(36).slice(-4)}_${nextIdx + 1}`;
			const nextPartial = resolveTemplateSource(sourceSpec);
			const equalShare = Number((1.0 / (nextIdx + 1)).toFixed(2));
			const updated = subStrategies.map((s) => ({ ...s, allocation_pct: equalShare }));
			const newSlot = normalizeSubStrategyObject(
				{
					...nextPartial,
					id: nextId,
					allocation_pct: Number((1.0 - equalShare * nextIdx).toFixed(2))
				},
				nextIdx
			);
			subStrategies = [...updated, newSlot];
			activeSubStrategyIndex = nextIdx;
			loadSlotIntoEditor(nextIdx);
		}
		addSubStrategySelectValue = '';
	}

	function applyTemplateToActiveSlot(sourceSpec: string) {
		if (!sourceSpec || subStrategies.length === 0) return;
		const idx = activeSubStrategyIndex;
		const cur = subStrategies[idx];
		const partial = resolveTemplateSource(sourceSpec);
		subStrategies[idx] = normalizeSubStrategyObject(
			{
				...cur,
				...partial,
				id: cur.id,
				allocation_pct: cur.allocation_pct,
				max_margin_usage_pct: cur.max_margin_usage_pct,
				activation_rules_text: cur.activation_rules_text,
				force_exit_on_deactivate: cur.force_exit_on_deactivate
			},
			idx
		);
		loadSlotIntoEditor(idx);
		slotTemplateSelectValue = '';
	}

	function removeSubStrategySlot(idx: number) {
		if (subStrategies.length <= 1) {
			subStrategies = [];
			activeSubStrategyIndex = 0;
			return;
		}
		syncActiveEditorToSlot();
		const remaining = subStrategies.filter((_, i) => i !== idx);
		if (remaining.length === 1) {
			const only = remaining[0];
			subStrategies = [];
			activeSubStrategyIndex = 0;
			applyConfigObjectToStudio(only, { resetMissingAdvanced: true, preserveSubStrategies: true });
			policyCode = only.policy_code || '';
			return;
		}
		const totalAlloc = remaining.reduce((acc, s) => acc + (Number(s.allocation_pct) || 0), 0);
		subStrategies = remaining.map((s) => ({
			...s,
			allocation_pct: totalAlloc > 0 ? Number((s.allocation_pct / totalAlloc).toFixed(2)) : Number((1 / remaining.length).toFixed(2))
		}));
		activeSubStrategyIndex = Math.min(activeSubStrategyIndex, subStrategies.length - 1);
		loadSlotIntoEditor(activeSubStrategyIndex);
	}

	function equalizeSubStrategyAllocations() {
		if (subStrategies.length === 0) return;
		syncActiveEditorToSlot();
		const share = Number((1.0 / subStrategies.length).toFixed(2));
		subStrategies = subStrategies.map((s, idx) => ({
			...s,
			allocation_pct: idx === subStrategies.length - 1 ? Number((1.0 - share * (subStrategies.length - 1)).toFixed(2)) : share
		}));
		syncSlotInputBuffers(activeSubStrategyIndex);
	}

	function buildSubStrategiesPayloadSnapshot(): any[] | undefined {
		if (subStrategies.length === 0) return undefined;
		const activeIdx = Math.max(0, Math.min(activeSubStrategyIndex, subStrategies.length - 1));
		return subStrategies.map((rawSlot, idx) => {
			const s = idx === activeIdx ? captureCurrentEditorAsSlot(rawSlot, idx) : rawSlot;
			return {
				id: s.id || `sub_${idx + 1}`,
				name: s.name || `Strategie ${idx + 1}`,
				source_run_id: s.source_run_id ?? null,
				allocation_pct: Number(s.allocation_pct ?? 1.0),
				max_margin_usage_pct: parseOptionalFloat(s.max_margin_usage_pct),
				activation_rules: (s.activation_rules_text || '')
					.split('\n')
					.map((r) => r.trim())
					.filter(Boolean),
				force_exit_on_deactivate: Boolean(s.force_exit_on_deactivate),
				legs: serializeLegsForConfig(s.legs),
				entry_filters: s.entry_filters,
				exit_rules: s.exit_rules,
				roll_rules: s.roll_rules || [],
				sizing_mode: s.sizing_mode || 'RISK_PCT',
				risk_pct: Number(s.risk_pct ?? 0.015),
				fixed_contracts: Number(s.fixed_contracts ?? 1),
				policy_code: s.policy_code?.trim() ? s.policy_code.trim() : undefined
			};
		});
	}

	function serializeSubStrategiesForPayload(): any[] | undefined {
		if (subStrategies.length === 0) return undefined;
		syncActiveEditorToSlot();
		return buildSubStrategiesPayloadSnapshot();
	}

	function addExperimentAsSubStrategy(exp: any) {
		if (!exp) return;
		const expId = String(exp.run_id ?? exp.id ?? exp.hypothesis_id);
		addSubStrategyFromSource(`EXP:${expId}`);
		saveFeedbackMessage = `"${(exp.hypothesis_text || `Run #${expId}`).slice(0, 32)}" als Sub-Strategie hinzugefügt!`;
		setTimeout(() => (saveFeedbackMessage = null), 3500);
		switchTab('studio');
	}

	function applyConfigObjectToStudio(cfg: any, options: { resetMissingAdvanced?: boolean; preserveSubStrategies?: boolean } = {}) {
		if (!cfg || typeof cfg !== 'object') return;
		const sym = inferSymbolFromConfig(cfg);
		if (sym) onSymbolChange(sym);

		if (!options.preserveSubStrategies) {
			if (Array.isArray(cfg.sub_strategies) && cfg.sub_strategies.length > 0) {
				subStrategies = cfg.sub_strategies.map((s: any, idx: number) => normalizeSubStrategyObject(s, idx, cfg));
				activeSubStrategyIndex = 0;
				syncSlotInputBuffers(0);
				const first = subStrategies[0];
				cfg = {
					...cfg,
					legs: first.legs,
					entry_filters: first.entry_filters,
					exit_rules: first.exit_rules,
					roll_rules: first.roll_rules,
					sizing_mode: first.sizing_mode,
					risk_pct: first.risk_pct,
					fixed_contracts: first.fixed_contracts,
					policy_code: first.policy_code || cfg.policy_code
				};
			} else {
				subStrategies = [];
				activeSubStrategyIndex = 0;
			}
		}

		if (cfg.start_date) startDate = cfg.start_date;
		if (cfg.end_date) endDate = cfg.end_date;
		if (cfg.initial_capital !== undefined && cfg.initial_capital !== null) initialCapital = cfg.initial_capital;
		if (cfg.slippage !== undefined && cfg.slippage !== null) slippage = cfg.slippage;
		if (cfg.sizing_mode) sizingMode = cfg.sizing_mode;
		if (cfg.risk_pct !== undefined && cfg.risk_pct !== null) riskPct = cfg.risk_pct;
		if (cfg.fixed_contracts !== undefined && cfg.fixed_contracts !== null) {
			fixedContracts = cfg.fixed_contracts;
		} else if (cfg.legs && Array.isArray(cfg.legs) && cfg.legs.length > 0 && cfg.legs[0]?.contracts) {
			fixedContracts = Number(cfg.legs[0].contracts) || 1;
		}
		if (cfg.margin_mode) marginMode = cfg.margin_mode;
		if (cfg.max_margin_usage_pct !== undefined && cfg.max_margin_usage_pct !== null) maxMarginUsagePct = cfg.max_margin_usage_pct;
		if (cfg.earn_interest !== undefined && cfg.earn_interest !== null) earnInterest = Boolean(cfg.earn_interest);
		if (cfg.sharpe_frequency) {
			sharpeFrequency = cfg.sharpe_frequency;
		} else if (options.resetMissingAdvanced) {
			sharpeFrequency = 'DAILY';
		}
		if (cfg.close_open_trades_on_end !== undefined && cfg.close_open_trades_on_end !== null) {
			closeOpenTradesOnEnd = Boolean(cfg.close_open_trades_on_end);
		} else if (options.resetMissingAdvanced) {
			closeOpenTradesOnEnd = false;
		}
		if (cfg.rebalance && typeof cfg.rebalance === 'object' && cfg.rebalance.enabled) {
			rebalanceEnabled = true;
			rebalanceTriggerMode = cfg.rebalance.trigger_mode || 'CALENDAR';
			rebalanceFrequency = cfg.rebalance.frequency || 'MONTHLY';
			rebalanceDriftThresholdPct =
				cfg.rebalance.drift_threshold_pct !== undefined && cfg.rebalance.drift_threshold_pct !== null
					? Math.round(Number(cfg.rebalance.drift_threshold_pct) * 10000) / 100
					: null;
			rebalanceScaleOpenOptions = Boolean(cfg.rebalance.scale_open_options);
			rebalanceMinDteForScaleUp = cfg.rebalance.min_dte_for_scale_up ?? 7;
		} else if (options.resetMissingAdvanced || cfg.rebalance === null || (cfg.rebalance && cfg.rebalance.enabled === false)) {
			rebalanceEnabled = false;
			rebalanceTriggerMode = 'CALENDAR';
			rebalanceFrequency = 'MONTHLY';
			rebalanceDriftThresholdPct = null;
			rebalanceScaleOpenOptions = false;
			rebalanceMinDteForScaleUp = 7;
		}

		if (cfg.legs && Array.isArray(cfg.legs) && cfg.legs.length > 0) {
			legs = cfg.legs.map((l: any, i: number) => ({
				action: l.action || 'BUY',
				option_type: l.option_type || 'P',
				mode: (i > 0 && l.strike_offset !== undefined && l.strike_offset !== null) ? 'OFFSET' : 'DELTA',
				target_delta: l.target_delta ?? 0.20,
				strike_offset: l.strike_offset ?? (l.option_type === 'C' ? 25 : -25),
				target_dte: l.target_dte ?? 30,
				contracts: l.contracts ?? 1
			}));
		}

		const ef = cfg.entry_filters || {};
		if (Array.isArray(ef.weekdays)) {
			weekdays = [...ef.weekdays];
		} else if (options.resetMissingAdvanced) {
			weekdays = [0, 1, 2, 3, 4];
		}
		customEntryRulesText = Array.isArray(ef.custom_entry_rules) ? ef.custom_entry_rules.join('\n') : '';
		minUnderlyingPrice = ef.min_underlying_price ?? (options.resetMissingAdvanced ? null : minUnderlyingPrice);
		minEntryPremium = ef.min_entry_premium ?? (options.resetMissingAdvanced ? null : minEntryPremium);
		smaPeriod = ef.sma_period ?? (options.resetMissingAdvanced ? 50 : smaPeriod);
		atrPeriod = ef.atr_period ?? (options.resetMissingAdvanced ? 14 : atrPeriod);
		distanceToSmaAtrMin = ef.distance_to_sma_atr_min ?? (options.resetMissingAdvanced ? null : distanceToSmaAtrMin);
		distanceToSmaAtrMax = ef.distance_to_sma_atr_max ?? (options.resetMissingAdvanced ? null : distanceToSmaAtrMax);
		minDaysBetweenEntries = ef.min_days_between_entries ?? (options.resetMissingAdvanced ? null : minDaysBetweenEntries);
		maxEntriesPerWeek = ef.max_entries_per_week ?? (options.resetMissingAdvanced ? null : maxEntriesPerWeek);
		maxEntriesPerMonth = ef.max_entries_per_month ?? (options.resetMissingAdvanced ? null : maxEntriesPerMonth);
		cooldownAfterExitDays = ef.cooldown_after_exit_days ?? (options.resetMissingAdvanced ? null : cooldownAfterExitDays);
		cooldownAfterLossDays = ef.cooldown_after_loss_days ?? (options.resetMissingAdvanced ? null : cooldownAfterLossDays);
		requireSignalReset = ef.require_signal_reset ?? (options.resetMissingAdvanced ? false : requireSignalReset);
		minSpotMovePctSinceLastEntry = ef.min_spot_move_pct_since_last_entry ?? (options.resetMissingAdvanced ? null : minSpotMovePctSinceLastEntry);

		const er = cfg.exit_rules || {};
		if (er.profit_target_pct !== undefined) {
			profitTargetPct = er.profit_target_pct;
		} else if (options.resetMissingAdvanced) {
			profitTargetPct = 0.50;
		}
		if (er.stop_loss_pct !== undefined) {
			stopLossPct = er.stop_loss_pct;
		} else if (options.resetMissingAdvanced) {
			stopLossPct = 2.00;
		}
		if (er.dte_limit !== undefined) {
			dteLimit = er.dte_limit;
		} else if (options.resetMissingAdvanced) {
			dteLimit = 2;
		}
		customExitRulesText = Array.isArray(er.custom_exit_rules) ? er.custom_exit_rules.join('\n') : '';

		applyRollRulesFromConfig(cfg.roll_rules);

		if (
			minUnderlyingPrice !== null ||
			minEntryPremium !== null ||
			smaPeriod !== 50 ||
			atrPeriod !== 14 ||
			distanceToSmaAtrMin !== null ||
			distanceToSmaAtrMax !== null ||
			minDaysBetweenEntries !== null ||
			maxEntriesPerWeek !== null ||
			maxEntriesPerMonth !== null ||
			cooldownAfterExitDays !== null ||
			cooldownAfterLossDays !== null ||
			requireSignalReset ||
			minSpotMovePctSinceLastEntry !== null ||
			sharpeFrequency !== 'DAILY' ||
			closeOpenTradesOnEnd
		) {
			showAdvancedConfig = true;
		}
	}

	async function saveCurrentStrategy() {
		if (!newStrategyName.trim() || isSavingStrategy) return;
		isSavingStrategy = true;
		const stratName = newStrategyName.trim();
		const currentSymbol = dataSymbol || 'SPX';
		const subPayload = serializeSubStrategiesForPayload();
		const strategyData = strategyToSaveOverride ? { ...strategyToSaveOverride } : {
			symbol: currentSymbol,
			start_date: startDate,
			end_date: endDate,
			initial_capital: initialCapital,
			slippage: slippage,
			sizing_mode: sizingMode,
			risk_pct: riskPct,
			fixed_contracts: fixedContracts,
			margin_mode: marginMode,
			max_margin_usage_pct: maxMarginUsagePct,
			earn_interest: earnInterest,
			sharpe_frequency: sharpeFrequency,
			close_open_trades_on_end: closeOpenTradesOnEnd,
			legs: serializeLegsForConfig(legs),
			entry_filters: serializeStudioEntryFilters(),
			exit_rules: serializeStudioExitRules(),
			roll_rules: buildRollRules(),
			policy_code: policyCode.trim() ? policyCode.trim() : undefined,
			sub_strategies: subPayload,
			rebalance: buildRebalancePayload()
		};

		try {
			const res = await fetch('/api/strategies/saved', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ name: stratName, config: strategyData })
			});
			if (res.ok) {
				const data = await res.json();
				savedStrategies = data.strategies || { ...savedStrategies, [stratName]: strategyData };
				selectedSavedStrategy = stratName;
				selectedPreset = 'CUSTOM';
				isSaveModalOpen = false;
				strategyToSaveOverride = null;
				newStrategyName = '';
				saveFeedbackMessage = `Strategie "${stratName}" gespeichert!`;
				setTimeout(() => (saveFeedbackMessage = null), 4000);
			} else {
				alert('Fehler beim Speichern der Strategie.');
			}
		} catch (e) {
			savedStrategies = { ...savedStrategies, [stratName]: strategyData };
			selectedSavedStrategy = stratName;
			selectedPreset = 'CUSTOM';
			isSaveModalOpen = false;
			strategyToSaveOverride = null;
			newStrategyName = '';
		} finally {
			isSavingStrategy = false;
		}
	}

	async function deleteSavedStrategy(name: string) {
		if (!confirm(`Strategie "${name}" wirklich löschen?`)) return;
		try {
			const res = await fetch(`/api/strategies/saved/${encodeURIComponent(name)}`, {
				method: 'DELETE'
			});
			if (res.ok) {
				const data = await res.json();
				savedStrategies = data.strategies;
				if (selectedSavedStrategy === name) selectedSavedStrategy = '';
			}
		} catch (e) {
			const copy = { ...savedStrategies };
			delete copy[name];
			savedStrategies = copy;
			if (selectedSavedStrategy === name) selectedSavedStrategy = '';
		}
	}

	function applyLoadedPolicyCode(explicitPolicyCode?: string | null) {
		const resolvedPolicy =
			(subStrategies.length > 0 ? subStrategies[0]?.policy_code : undefined) ||
			explicitPolicyCode ||
			'';
		if (resolvedPolicy) {
			policyCode = resolvedPolicy;
			showPolicyEditor = true;
			validatePolicyCode();
		} else {
			policyCode = '';
			policyValidationStatus = null;
		}
	}

	function loadSavedStrategyIntoStudio(name: string) {
		const strat = savedStrategies[name];
		if (!strat) return;
		selectedSavedStrategy = name;
		selectedPreset = 'CUSTOM';

		applyConfigObjectToStudio(strat, { resetMissingAdvanced: true });
		applyLoadedPolicyCode(strat.policy_code);

		saveFeedbackMessage = `Strategie "${name}" geladen!`;
		setTimeout(() => (saveFeedbackMessage = null), 3000);
	}

	function applyPreset(preset: PresetKey) {
		selectedPreset = preset;
		useRolling = false;
		rollTriggerRule = '';
		if (preset === 'BULL_PUT_SPREAD') {
			legs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
				{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 30, contracts: 1 }
			];
			profitTargetPct = 0.50;
			stopLossPct = 2.00;
		} else if (preset === 'BEAR_CALL_SPREAD') {
			legs = [
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
				{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 30, contracts: 1 }
			];
			profitTargetPct = 0.50;
			stopLossPct = 2.00;
		} else if (preset === 'IRON_CONDOR') {
			legs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
				{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 45, contracts: 1 },
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
				{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 45, contracts: 1 }
			];
			profitTargetPct = 0.50;
			stopLossPct = 2.00;
		} else if (preset === 'STRANGLE') {
			legs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 },
				{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 }
			];
			profitTargetPct = 0.50;
			stopLossPct = 2.50;
		} else if (preset === 'NAKED_PUT') {
			legs = [
				{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 }
			];
			profitTargetPct = 0.50;
			stopLossPct = 2.50;
		}
	}

	function addLeg() {
		legs.push({
			action: 'BUY',
			option_type: 'P',
			mode: 'OFFSET',
			strike_offset: -25,
			target_delta: 0.05,
			target_dte: legs[0]?.target_dte || 30,
			contracts: 1
		});
		selectedPreset = 'CUSTOM';
	}

	function removeLeg(index: number) {
		if (legs.length <= 1) return;
		legs.splice(index, 1);
		selectedPreset = 'CUSTOM';
	}

	// Strategy Horizon & Capital
	let startDate = $state('2023-01-01');
	let endDate = $state('2023-12-31');
	let initialCapital = $state(100000);
	let slippage = $state(0.05);
	let sizingMode = $state<'RISK_PCT' | 'STATIC'>('RISK_PCT');
	let riskPct = $state(0.015);
	let fixedContracts = $state(1);
	let marginMode = $state<'REG_T' | 'CASH_SECURED'>('REG_T');
	let maxMarginUsagePct = $state(1.0);
	let earnInterest = $state(true);
	let sharpeFrequency = $state<'DAILY' | 'WEEKLY' | 'MONTHLY'>('DAILY');
	let closeOpenTradesOnEnd = $state(false);
	let showAdvancedConfig = $state(false);

	// Entry Filters & Timing
	let weekdays = $state<number[]>([0, 2, 4]); // 0=Mo, 1=Di, 2=Mi, 3=Do, 4=Fr
	let minUnderlyingPrice = $state<number | null>(null);
	let minEntryPremium = $state<number | null>(null);
	let smaPeriod = $state<number>(50);
	let atrPeriod = $state<number>(14);
	let distanceToSmaAtrMin = $state<number | null>(null);
	let distanceToSmaAtrMax = $state<number | null>(null);
	// Entry-Stop / Throttling
	let minDaysBetweenEntries = $state<number | null>(null);
	let maxEntriesPerWeek = $state<number | null>(null);
	let maxEntriesPerMonth = $state<number | null>(null);
	let cooldownAfterExitDays = $state<number | null>(null);
	let cooldownAfterLossDays = $state<number | null>(null);
	let requireSignalReset = $state<boolean>(false);
	let minSpotMovePctSinceLastEntry = $state<number | null>(null);
	const weekdayLabels = [
		{ id: 0, label: 'Mo' },
		{ id: 1, label: 'Di' },
		{ id: 2, label: 'Mi' },
		{ id: 3, label: 'Do' },
		{ id: 4, label: 'Fr' }
	];

	function toggleWeekday(dayId: number) {
		if (weekdays.includes(dayId)) {
			if (weekdays.length > 1) {
				weekdays = weekdays.filter((d) => d !== dayId);
			}
		} else {
			weekdays = [...weekdays, dayId].sort();
		}
	}

	// Exit Rules & Risk Management
	let profitTargetPct = $state<number | null>(0.50);
	let stopLossPct = $state<number | null>(2.00);
	let dteLimit = $state<number | null>(2);

	// Custom Rules (Simple indicator expressions for Entry and Exit)
	let customEntryRulesText = $state('');
	let customExitRulesText = $state('');
	let showCheatSheet = $state(false);

	// Composable Python Policy & Editor
	let showPolicyEditor = $state(false);
	let policyCode = $state<string>('');
	let policyValidationStatus = $state<{ valid: boolean; message: string } | null>(null);
	let isValidatingPolicy = $state(false);

	async function validatePolicyCode() {
		if (!policyCode.trim()) {
			policyValidationStatus = { valid: true, message: 'Keine Policy aktiv (Standard-Engine-Logik).' };
			return;
		}
		isValidatingPolicy = true;
		try {
			const res = await fetch('/api/policies/validate', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ policy_code: policyCode })
			});
			if (res.ok) {
				policyValidationStatus = await res.json();
			} else {
				policyValidationStatus = { valid: false, message: 'Validierungs-Endpoint nicht erreichbar.' };
			}
		} catch (e) {
			policyValidationStatus = { valid: false, message: `Netzwerkfehler: ${e}` };
		} finally {
			isValidatingPolicy = false;
		}
	}

	function loadPolicyTemplate(type: 'DELTA_ROLL' | 'VIX_SIZING' | 'DTE_DEFENSE' | 'NONE') {
		if (type === 'NONE') {
			policyCode = '';
			policyValidationStatus = null;
		} else if (type === 'DELTA_ROLL') {
			policyCode = `class DeltaRollAdjustmentPolicy:
    """Verteidigt Short Legs sobald Delta über 0.30 steigt durch Rollen auf 35 DTE."""
    def evaluate(self, trade, quote_date, chain, market_data):
        for leg in trade.legs:
            if leg.action == "SELL" and abs(leg.delta) >= 0.30:
                return [RollTradeAction(action_type="RECENTER", target_dte=35, target_delta=0.20, min_roll_premium=0.15)]
        return []`;
			validatePolicyCode();
		} else if (type === 'VIX_SIZING') {
			policyCode = `class DynamicVixSizingPolicy:
    """Halbiert die Kontraktanzahl wenn der VIX über 25 steigt."""
    def calculate_contracts(self, portfolio, setup, market_data):
        vix = market_data.get("vix", market_data.get("VIX", 18.0))
        equity = portfolio.get_total_equity()
        risk_budget = equity * (0.01 if vix > 25.0 else 0.02)
        risk_per_contract = setup.get("risk_per_contract", 1000.0)
        denom = risk_per_contract if risk_per_contract > 0 else 1000.0
        return max(1, int(risk_budget / denom))`;
			validatePolicyCode();
		} else if (type === 'DTE_DEFENSE') {
			policyCode = `class DteDefenseExitPolicy:
    """Schließt alle Positionen strikt bei 5 DTE um Gamma-Explosionen zu verhindern."""
    def evaluate(self, trade, quote_date, chain, market_data):
        if trade.get_dte(quote_date) <= 5:
            return [CloseTradeAction(reason="DTE_DEFENSE_EXIT")]
        return []`;
			validatePolicyCode();
		}
	}

	// Tracking Parameters Set by Agent
	let agentModifiedFields = $state<Record<string, { oldValue: any; newValue: any }>>({});
	let hasAgentModifications = $derived(Object.keys(agentModifiedFields).length > 0);

	function clearAgentModifications() {
		agentModifiedFields = {};
	}

	// Chat Messages & State
	interface ChatMessage {
		role: 'user' | 'agent';
		text: string;
		code?: string;
		suggestedConfig?: Record<string, any>;
		changedFields?: string[];
	}

	let chatMessages = $state<ChatMessage[]>([
		{
			role: 'agent',
			text: 'Willkommen Patrick! Ich bin dein quantitativer Options-Co-Pilot.\n\nDu kannst Strategien frei im Editor konfigurieren oder sie mit mir diskutieren (z.B. "Rolle Puts bei 0.30 Delta" oder "Passe Parameter für geringeren Drawdown an"). Sobald ich Parameter oder Policies anpasse, siehst du sie hier transparent aufgeführt und kannst sie mit einem Klick in deinen Editor übernehmen.'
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

	function applyAgentConfig(rawSuggested: Record<string, any>, customPolicy?: string) {
		const suggested: Record<string, any> = {
			...(rawSuggested?.entry_filters && typeof rawSuggested.entry_filters === 'object' ? rawSuggested.entry_filters : {}),
			...(rawSuggested?.exit_rules && typeof rawSuggested.exit_rules === 'object' ? rawSuggested.exit_rules : {}),
			...(rawSuggested || {})
		};
		const newModified: Record<string, { oldValue: any; newValue: any }> = {};

		if (suggested.symbol !== undefined && String(suggested.symbol).trim()) {
			const nextSym = String(suggested.symbol).trim().toUpperCase();
			newModified['Symbol'] = { oldValue: dataSymbol, newValue: nextSym };
			onSymbolChange(nextSym);
		}
		if (suggested.start_date !== undefined) {
			newModified['Startdatum'] = { oldValue: startDate, newValue: suggested.start_date };
			startDate = suggested.start_date;
		}
		if (suggested.end_date !== undefined) {
			newModified['Enddatum'] = { oldValue: endDate, newValue: suggested.end_date };
			endDate = suggested.end_date;
		}
		if (suggested.initial_capital !== undefined) {
			newModified['Startkapital'] = { oldValue: initialCapital, newValue: suggested.initial_capital };
			initialCapital = suggested.initial_capital;
		}
		if (suggested.slippage !== undefined) {
			newModified['Slippage'] = { oldValue: slippage, newValue: suggested.slippage };
			slippage = suggested.slippage;
		}
		if (suggested.risk_pct !== undefined) {
			newModified['Risiko %'] = { oldValue: `${(riskPct * 100).toFixed(1)}%`, newValue: `${(suggested.risk_pct * 100).toFixed(1)}%` };
			riskPct = suggested.risk_pct;
		}
		if (suggested.profit_target_pct !== undefined) {
			newModified['Profit Target'] = {
				oldValue: profitTargetPct !== null ? `${(profitTargetPct * 100).toFixed(0)}%` : 'Inaktiv',
				newValue: suggested.profit_target_pct !== null ? `${(suggested.profit_target_pct * 100).toFixed(0)}%` : 'Inaktiv'
			};
			profitTargetPct = suggested.profit_target_pct;
		}
		if (suggested.stop_loss_pct !== undefined) {
			newModified['Stop Loss'] = {
				oldValue: stopLossPct !== null ? `${(stopLossPct * 100).toFixed(0)}%` : 'Inaktiv',
				newValue: suggested.stop_loss_pct !== null ? `${(suggested.stop_loss_pct * 100).toFixed(0)}%` : 'Inaktiv'
			};
			stopLossPct = suggested.stop_loss_pct;
		}
		if (suggested.dte_limit !== undefined) {
			newModified['DTE Limit'] = { oldValue: `${dteLimit ?? '-'}d`, newValue: `${suggested.dte_limit ?? '-'}d` };
			dteLimit = suggested.dte_limit;
		}
		if (suggested.weekdays !== undefined && Array.isArray(suggested.weekdays)) {
			newModified['Wochentage'] = { oldValue: weekdays.join(','), newValue: suggested.weekdays.join(',') };
			weekdays = suggested.weekdays;
		}
		if (suggested.min_underlying_price !== undefined) {
			newModified['Min. Kurs'] = { oldValue: minUnderlyingPrice ?? '-', newValue: suggested.min_underlying_price ?? '-' };
			minUnderlyingPrice = suggested.min_underlying_price;
			if (minUnderlyingPrice !== null) showAdvancedConfig = true;
		}
		if (suggested.min_entry_premium !== undefined) {
			newModified['Min. Prämie'] = { oldValue: minEntryPremium ?? '-', newValue: suggested.min_entry_premium ?? '-' };
			minEntryPremium = suggested.min_entry_premium;
			if (minEntryPremium !== null) showAdvancedConfig = true;
		}
		if (suggested.sma_period !== undefined && suggested.sma_period !== null) {
			newModified['SMA Period'] = { oldValue: smaPeriod, newValue: suggested.sma_period };
			smaPeriod = Number(suggested.sma_period);
			if (smaPeriod !== 50) showAdvancedConfig = true;
		}
		if (suggested.atr_period !== undefined && suggested.atr_period !== null) {
			newModified['ATR Period'] = { oldValue: atrPeriod, newValue: suggested.atr_period };
			atrPeriod = Number(suggested.atr_period);
			if (atrPeriod !== 14) showAdvancedConfig = true;
		}
		if (suggested.distance_to_sma_atr_min !== undefined) {
			newModified['SMA/ATR Min'] = { oldValue: distanceToSmaAtrMin ?? '-', newValue: suggested.distance_to_sma_atr_min ?? '-' };
			distanceToSmaAtrMin = suggested.distance_to_sma_atr_min;
			if (distanceToSmaAtrMin !== null) showAdvancedConfig = true;
		}
		if (suggested.distance_to_sma_atr_max !== undefined) {
			newModified['SMA/ATR Max'] = { oldValue: distanceToSmaAtrMax ?? '-', newValue: suggested.distance_to_sma_atr_max ?? '-' };
			distanceToSmaAtrMax = suggested.distance_to_sma_atr_max;
			if (distanceToSmaAtrMax !== null) showAdvancedConfig = true;
		}
		if (suggested.min_days_between_entries !== undefined) {
			newModified['Min. Tage zwischen Entries'] = { oldValue: minDaysBetweenEntries ?? '-', newValue: suggested.min_days_between_entries ?? '-' };
			minDaysBetweenEntries = suggested.min_days_between_entries;
			if (minDaysBetweenEntries !== null) showAdvancedConfig = true;
		}
		if (suggested.max_entries_per_week !== undefined) {
			newModified['Max. Entries / Woche'] = { oldValue: maxEntriesPerWeek ?? '-', newValue: suggested.max_entries_per_week ?? '-' };
			maxEntriesPerWeek = suggested.max_entries_per_week;
			if (maxEntriesPerWeek !== null) showAdvancedConfig = true;
		}
		if (suggested.max_entries_per_month !== undefined) {
			newModified['Max. Entries / Monat'] = { oldValue: maxEntriesPerMonth ?? '-', newValue: suggested.max_entries_per_month ?? '-' };
			maxEntriesPerMonth = suggested.max_entries_per_month;
			if (maxEntriesPerMonth !== null) showAdvancedConfig = true;
		}
		if (suggested.cooldown_after_exit_days !== undefined) {
			newModified['Cooldown nach Exit'] = { oldValue: cooldownAfterExitDays ?? '-', newValue: suggested.cooldown_after_exit_days ?? '-' };
			cooldownAfterExitDays = suggested.cooldown_after_exit_days;
			if (cooldownAfterExitDays !== null) showAdvancedConfig = true;
		}
		if (suggested.cooldown_after_loss_days !== undefined) {
			newModified['Cooldown nach Verlust'] = { oldValue: cooldownAfterLossDays ?? '-', newValue: suggested.cooldown_after_loss_days ?? '-' };
			cooldownAfterLossDays = suggested.cooldown_after_loss_days;
			if (cooldownAfterLossDays !== null) showAdvancedConfig = true;
		}
		if (suggested.require_signal_reset !== undefined) {
			newModified['Signal-Reset erforderlich'] = { oldValue: requireSignalReset ? 'Ja' : 'Nein', newValue: suggested.require_signal_reset ? 'Ja' : 'Nein' };
			requireSignalReset = Boolean(suggested.require_signal_reset);
			if (requireSignalReset) showAdvancedConfig = true;
		}
		if (suggested.min_spot_move_pct_since_last_entry !== undefined) {
			newModified['Min. Kursbewegung (%)'] = { oldValue: minSpotMovePctSinceLastEntry ?? '-', newValue: suggested.min_spot_move_pct_since_last_entry ?? '-' };
			minSpotMovePctSinceLastEntry = suggested.min_spot_move_pct_since_last_entry;
			if (minSpotMovePctSinceLastEntry !== null) showAdvancedConfig = true;
		}
		if (suggested.sharpe_frequency !== undefined) {
			newModified['Sharpe Frequenz'] = { oldValue: sharpeFrequency, newValue: suggested.sharpe_frequency };
			sharpeFrequency = suggested.sharpe_frequency;
			if (sharpeFrequency !== 'DAILY') showAdvancedConfig = true;
		}
		if (suggested.close_open_trades_on_end !== undefined) {
			newModified['Ende schließen'] = { oldValue: closeOpenTradesOnEnd, newValue: Boolean(suggested.close_open_trades_on_end) };
			closeOpenTradesOnEnd = Boolean(suggested.close_open_trades_on_end);
			if (closeOpenTradesOnEnd) showAdvancedConfig = true;
		}
		if (suggested.sizing_mode !== undefined) {
			newModified['Sizing Modus'] = { oldValue: sizingMode, newValue: suggested.sizing_mode };
			sizingMode = suggested.sizing_mode;
		}
		if (suggested.margin_mode !== undefined) {
			newModified['Margin-Modell'] = { oldValue: marginMode, newValue: suggested.margin_mode };
			marginMode = suggested.margin_mode;
		}
		if (suggested.max_margin_usage_pct !== undefined) {
			newModified['Max Margin %'] = { oldValue: `${(maxMarginUsagePct * 100).toFixed(0)}%`, newValue: `${(suggested.max_margin_usage_pct * 100).toFixed(0)}%` };
			maxMarginUsagePct = suggested.max_margin_usage_pct;
		}
		if (suggested.earn_interest !== undefined) {
			newModified['Cash-Zinsen'] = { oldValue: earnInterest ? 'Aktiv' : 'Inaktiv', newValue: suggested.earn_interest ? 'Aktiv' : 'Inaktiv' };
			earnInterest = suggested.earn_interest;
		}
		if (suggested.custom_entry_rules !== undefined) {
			const text = Array.isArray(suggested.custom_entry_rules)
				? suggested.custom_entry_rules.join('\n')
				: String(suggested.custom_entry_rules);
			newModified['Entry-Regeln'] = { oldValue: customEntryRulesText || '(keine)', newValue: text || '(keine)' };
			customEntryRulesText = text;
		}
		if (suggested.custom_exit_rules !== undefined) {
			const text = Array.isArray(suggested.custom_exit_rules)
				? suggested.custom_exit_rules.join('\n')
				: String(suggested.custom_exit_rules);
			newModified['Exit-Regeln'] = { oldValue: customExitRulesText || '(keine)', newValue: text || '(keine)' };
			customExitRulesText = text;
		}
		if (suggested.legs && Array.isArray(suggested.legs)) {
			newModified['Options-Legs'] = { oldValue: `${legs.length} Legs`, newValue: `${suggested.legs.length} Legs` };
			legs = suggested.legs.map((l: any, i: number) => ({
				action: l.action || 'BUY',
				option_type: l.option_type || 'P',
				mode: (i > 0 && l.strike_offset !== undefined && l.strike_offset !== null) ? 'OFFSET' : 'DELTA',
				target_delta: l.target_delta ?? 0.20,
				strike_offset: l.strike_offset ?? (l.option_type === 'C' ? 25 : -25),
				target_dte: l.target_dte ?? 30,
				contracts: l.contracts ?? 1
			}));
			selectedPreset = 'CUSTOM';
		} else {
			if (suggested.target_dte !== undefined) {
				newModified['Target DTE'] = { oldValue: legs[0]?.target_dte, newValue: suggested.target_dte };
				legs = legs.map((l) => ({ ...l, target_dte: suggested.target_dte }));
			}
			if (suggested.target_delta !== undefined) {
				newModified['Target Delta'] = { oldValue: legs[0]?.target_delta, newValue: suggested.target_delta };
				legs = legs.map((l, i) => (i === 0 || (l.action === 'SELL' && l.mode !== 'OFFSET') ? { ...l, target_delta: suggested.target_delta } : l));
			}
			if (suggested.strike_offset !== undefined && legs.length > 1) {
				const offMag = Math.abs(Number(suggested.strike_offset));
				newModified['Strike Offset'] = { oldValue: legs[1]?.strike_offset, newValue: suggested.strike_offset };
				legs = legs.map((l, i) => (i > 0 && (l.mode === 'OFFSET' || l.action === 'BUY') ? { ...l, mode: 'OFFSET', strike_offset: l.option_type === 'P' ? -offMag : offMag } : l));
			}
		}

		if (suggested.roll_rules && Array.isArray(suggested.roll_rules)) {
			newModified['Roll-Regeln'] = { oldValue: useRolling ? 'Aktiv' : 'Inaktiv', newValue: suggested.roll_rules.length > 0 ? 'Aktiv' : 'Inaktiv' };
			applyRollRulesFromConfig(suggested.roll_rules);
		}

		if (Array.isArray(suggested.sub_strategies) && suggested.sub_strategies.length > 0) {
			newModified['Sub-Strategien'] = {
				oldValue: subStrategies.length > 0 ? `${subStrategies.length} Slots` : 'Einzelstrategie',
				newValue: `${suggested.sub_strategies.length} Slots`
			};
			subStrategies = suggested.sub_strategies.map((s: any, idx: number) => normalizeSubStrategyObject(s, idx));
			activeSubStrategyIndex = 0;
			loadSlotIntoEditor(0);
		}

		if (customPolicy) {
			newModified['Composable Policy'] = { oldValue: policyCode ? 'Bisherige Policy' : 'Keine', newValue: 'Neue synthetisierte Policy' };
			policyCode = customPolicy;
			showPolicyEditor = true;
			validatePolicyCode();
		}

		agentModifiedFields = { ...agentModifiedFields, ...newModified };
	}

	async function sendMessage() {
		if (!chatInput.trim() || isChatLoading) return;
		const userMsg = chatInput.trim();
		chatMessages.push({ role: 'user', text: userMsg });
		chatInput = '';
		isChatLoading = true;

		const subPayload = serializeSubStrategiesForPayload();
		const currentCfg = {
			symbol: dataSymbol || 'SPX',
			start_date: startDate,
			end_date: endDate,
			initial_capital: initialCapital,
			slippage: slippage,
			legs: serializeLegsForConfig(legs),
			...serializeStudioEntryFilters(),
			...serializeStudioExitRules(),
			sizing_mode: sizingMode,
			risk_pct: riskPct,
			fixed_contracts: sizingMode === 'STATIC' ? fixedContracts : null,
			margin_mode: marginMode,
			max_margin_usage_pct: maxMarginUsagePct,
			earn_interest: earnInterest,
			sharpe_frequency: sharpeFrequency,
			close_open_trades_on_end: closeOpenTradesOnEnd,
			roll_rules: buildRollRules(),
			policy_code: policyCode || undefined,
			sub_strategies: subPayload,
			rebalance: buildRebalancePayload()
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
				const msgObj: ChatMessage = {
					role: 'agent',
					text: data.reply,
					code: data.policy_code || undefined,
					suggestedConfig: data.suggested_config || undefined,
					changedFields: data.changed_fields || []
				};
				chatMessages.push(msgObj);

				// If suggested config or policy code is present, auto-apply it cleanly
				if (data.suggested_config || data.policy_code) {
					applyAgentConfig(data.suggested_config || {}, data.policy_code || undefined);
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

	// Backtest Execution & Results State
	let isRunningBacktest = $state(false);
	let backtestMetrics = $state<any>(null);
	let backtestDuration = $state<number | null>(null);
	let elapsedSeconds = $state(0);
	let timerInterval: any = null;
	let showBenchmark = $state(true);
	let isRunningStressTest = $state(false);
	let stressTestResults = $state<any[] | null>(null);
	let stressTestError = $state<string | null>(null);
	let expandedTradeIds = $state<Record<string, boolean>>({});
	let equityCurve = $state<
		Array<{
			quote_date: string;
			total_equity: number;
			underlying_equity?: number | null;
			underlying_last?: number | null;
		}>
	>([]);
	let trades = $state<any[]>([]);
	let tradesFilter = $state<'ALL' | 'WINS' | 'LOSSES'>('ALL');
	let tradesStrategyFilter = $state<string>('ALL');
	let availableTradeStrategies = $derived.by(() => {
		const map = new Map<string, string>();
		for (const t of trades) {
			const sid = t.strategy_id || 'main';
			if (!map.has(sid)) {
				map.set(sid, t.strategy_name || sid);
			}
		}
		return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
	});
	let filteredTrades = $derived(
		trades.filter((t) => {
			if (tradesStrategyFilter !== 'ALL' && (t.strategy_id || 'main') !== tradesStrategyFilter) return false;
			if (tradesFilter === 'WINS') return t.pnl > 0;
			if (tradesFilter === 'LOSSES') return t.pnl <= 0;
			return true;
		})
	);

	function toggleTradeRow(tradeId: string) {
		expandedTradeIds = {
			...expandedTradeIds,
			[tradeId]: !expandedTradeIds[tradeId]
		};
	}

	// Interactive SVG Chart Tooltip
	let hoveredIndex = $state<number | null>(null);

	let hasBenchmarkData = $derived(
		equityCurve.some((d) => d.underlying_equity !== null && d.underlying_equity !== undefined)
	);

	let allChartEquityValues = $derived(
		equityCurve.flatMap((d) => {
			const arr = [d.total_equity];
			if (showBenchmark && d.underlying_equity !== null && d.underlying_equity !== undefined) {
				arr.push(d.underlying_equity);
			}
			return arr;
		})
	);

	let minEq = $derived(
		allChartEquityValues.length ? Math.min(...allChartEquityValues) * 0.98 : 0
	);
	let maxEq = $derived(
		allChartEquityValues.length ? Math.max(...allChartEquityValues) * 1.02 : 100000
	);
	let eqRange = $derived(maxEq - minEq || 1);
	const svgWidth = 800;
	const svgHeight = 220;
	let chartPoints = $derived(
		equityCurve.map((d, i) => {
			const x = equityCurve.length > 1 ? (i / (equityCurve.length - 1)) * svgWidth : 0;
			const y = svgHeight - ((d.total_equity - minEq) / eqRange) * (svgHeight - 30) - 15;
			const bnhY =
				d.underlying_equity !== null && d.underlying_equity !== undefined
					? svgHeight - ((d.underlying_equity - minEq) / eqRange) * (svgHeight - 30) - 15
					: null;
			return { x, y, bnhY, ...d };
		})
	);
	let pathString = $derived(
		chartPoints.reduce((acc, p, i) => `${acc} ${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`, '')
	);
	let areaString = $derived(
		pathString ? `${pathString} L ${svgWidth} ${svgHeight} L 0 ${svgHeight} Z` : ''
	);
	let bnhPathString = $derived(
		showBenchmark
			? chartPoints
					.filter((p) => p.bnhY !== null)
					.reduce(
						(acc, p, i) =>
							`${acc} ${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${(p.bnhY as number).toFixed(1)}`,
						''
					)
			: ''
	);
	let baselineY = $derived(
		svgHeight - ((initialCapital - minEq) / eqRange) * (svgHeight - 30) - 15
	);

	const ddSvgHeight = 105;
	let drawdownSeries = $derived.by(() => {
		let stratPeak = 0;
		let bnhPeak = 0;
		return equityCurve.map((d) => {
			const eq = d.total_equity;
			if (eq > stratPeak) stratPeak = eq;
			const stratDd = stratPeak > 0 ? ((eq - stratPeak) / stratPeak) * 100 : 0;

			let bnhDd: number | null = null;
			if (d.underlying_equity !== null && d.underlying_equity !== undefined) {
				if (d.underlying_equity > bnhPeak) bnhPeak = d.underlying_equity;
				bnhDd = bnhPeak > 0 ? ((d.underlying_equity - bnhPeak) / bnhPeak) * 100 : 0;
			}
			return { quote_date: d.quote_date, stratDd, bnhDd };
		});
	});
	let minDrawdownPct = $derived.by(() => {
		const vals = drawdownSeries.flatMap((d) => {
			const arr = [d.stratDd];
			if (showBenchmark && d.bnhDd !== null) arr.push(d.bnhDd);
			return arr;
		});
		const minVal = vals.length ? Math.min(...vals, 0) : 0;
		return Math.min(-1, minVal * 1.12);
	});
	let drawdownPoints = $derived(
		drawdownSeries.map((d, i) => {
			const x = drawdownSeries.length > 1 ? (i / (drawdownSeries.length - 1)) * svgWidth : 0;
			const span = Math.abs(minDrawdownPct) || 1;
			const plotH = ddSvgHeight - 20;
			const y = 8 + (Math.abs(d.stratDd) / span) * plotH;
			const bnhY = d.bnhDd !== null ? 8 + (Math.abs(d.bnhDd) / span) * plotH : null;
			return { x, y, bnhY, ...d };
		})
	);
	let ddPathString = $derived(
		drawdownPoints.reduce((acc, p, i) => `${acc} ${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`, '')
	);
	let ddAreaString = $derived(
		ddPathString ? `${ddPathString} L ${svgWidth} 8 L 0 8 Z` : ''
	);
	let bnhDdPathString = $derived(
		showBenchmark
			? drawdownPoints
					.filter((p) => p.bnhY !== null)
					.reduce(
						(acc, p, i) =>
							`${acc} ${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${(p.bnhY as number).toFixed(1)}`,
						''
					)
			: ''
	);

	function buildStudioBacktestPayload() {
		const currentSymbol = dataSymbol || 'SPX';
		const subPayload = serializeSubStrategiesForPayload();
		return {
			symbol: currentSymbol,
			start_date: startDate,
			end_date: endDate,
			initial_capital: initialCapital,
			slippage: slippage,
			index_file_path: `historical_data/${currentSymbol}/${currentSymbol.toLowerCase()}_index_history.parquet`,
			options_dir: `historical_data/${currentSymbol}/parquet`,
			legs: serializeLegsForConfig(legs),
			entry_filters: serializeStudioEntryFilters(),
			exit_rules: serializeStudioExitRules(),
			roll_rules: buildRollRules(),
			sizing_mode: sizingMode,
			risk_pct: riskPct,
			fixed_contracts: sizingMode === 'STATIC' ? fixedContracts : null,
			margin_mode: marginMode,
			max_margin_usage_pct: maxMarginUsagePct,
			earn_interest: earnInterest,
			sharpe_frequency: sharpeFrequency,
			close_open_trades_on_end: closeOpenTradesOnEnd,
			policy_code: policyCode.trim() ? policyCode.trim() : undefined,
			sub_strategies: subPayload,
			rebalance: buildRebalancePayload()
		};
	}

	async function runStudioStressTest() {
		if (isRunningStressTest) return;
		isRunningStressTest = true;
		stressTestError = null;
		try {
			const payload = buildStudioBacktestPayload();
			const res = await fetch('/api/backtest/stress-test', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			});
			if (res.ok) {
				const data = await res.json();
				stressTestResults = data.results || [];
				loadTopExperiments();
			} else {
				const err = await res.json().catch(() => null);
				stressTestError = err?.detail || `${res.status} ${res.statusText}`;
			}
		} catch (e) {
			stressTestError = `Verbindungsfehler beim Stresstest: ${e}`;
		} finally {
			isRunningStressTest = false;
		}
	}

	function applyBacktestResultToStudio(data: any, fallbackDuration: number | null = null) {
		backtestMetrics = data.metrics;
		backtestDuration = data.metrics?.execution_time_seconds ?? fallbackDuration;
		trades = data.trades || [];
		equityCurve = (data.daily_records || []).map((r: any) => ({
			quote_date: r.quote_date || r.date,
			total_equity: r.total_equity || r.equity || initialCapital,
			underlying_equity: r.underlying_equity ?? null,
			underlying_last: r.underlying_last ?? null
		}));
	}

	async function loadLatestBacktest() {
		try {
			const res = await fetch('/api/backtest/latest');
			if (!res.ok) return;
			const data = await res.json();
			if (data?.status !== 'SUCCESS' || !data?.config || !data?.metrics) return;
			if (isRunningBacktest) return;

			selectedSavedStrategy = '';
			selectedPreset = 'CUSTOM';
			applyConfigObjectToStudio(data.config, { resetMissingAdvanced: true });
			applyLoadedPolicyCode(data.config.policy_code);

			applyBacktestResultToStudio(data, null);
		} catch (e) {
			console.warn('Could not load latest backtest:', e);
		}
	}

	async function runActiveBacktest() {
		isRunningBacktest = true;
		backtestDuration = null;
		stressTestResults = null;
		stressTestError = null;
		expandedTradeIds = {};
		elapsedSeconds = 0;
		if (timerInterval) clearInterval(timerInterval);
		timerInterval = setInterval(() => {
			elapsedSeconds = Number((elapsedSeconds + 0.1).toFixed(1));
		}, 100);
		try {
			const payload = buildStudioBacktestPayload();

			const res = await fetch('/api/backtest/run', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			});
			if (res.ok) {
				const data = await res.json();
				applyBacktestResultToStudio(data, elapsedSeconds);
				loadTopExperiments();
			} else {
				let errDetail = '';
				try {
					const err = await res.json();
					errDetail = err.detail || err.message || JSON.stringify(err);
				} catch (_) {
					const rawText = await res.text().catch(() => '');
					errDetail = rawText ? rawText.slice(0, 160) : `${res.status} ${res.statusText}`;
				}
				if (res.status === 502 || res.status === 504) {
					alert(`Server-Verbindung unterbrochen (${res.status} Bad Gateway):\n\nDer Server wurde während des Backtests neu gestartet (z.B. durch ein automatisches Dokploy-Deployment), hat ein Proxy-Timeout erreicht oder wurde beendet. Die Optionsdaten liegen lokal vor und benötigen keine externe Internetverbindung. Bitte versuche es in wenigen Sekunden erneut.`);
				} else {
					alert(`Backtest Fehler (${res.status}): ${errDetail}`);
				}
			}
		} catch (e) {
			alert(`Verbindungsfehler beim Backtest: ${e}`);
		} finally {
			if (timerInterval) clearInterval(timerInterval);
			isRunningBacktest = false;
		}
	}

	// Autonomous Lab State
	let researchGoal = $state('Optimiere SPX 20-Delta Put Spreads für Sharpe > 1.3 und MaxDD < 10%');
	let maxIterations = $state(3);
	let isSweeping = $state(false);
	let sweepStatus = $state('Bereit');
	let sweepRunStatus = $state<'IDLE' | 'RUNNING' | 'COMPLETED' | 'CANCELLED' | 'ERROR' | 'INTERRUPTED'>('IDLE');
	let sweepSessionId = $state<string | null>(null);
	let sweepGoalPrompt = $state<string | null>(null);
	let sweepStartedAt = $state<string | null>(null);
	let sweepFinishedAt = $state<string | null>(null);
	let sweepLogs = $state<any[]>([]);
	let sweepResults = $state<any[]>([]);
	let showSweepLogs = $state(false);
	let sweepPollTimer: ReturnType<typeof setInterval> | null = null;

	// Lab Chat & Continue Research State
	type LabChatMessage = {
		id?: number;
		role: 'user' | 'assistant' | string;
		text: string;
		content?: string;
		suggested_follow_up?: string | null;
		created_at?: string;
	};
	let labChatMessages = $state<LabChatMessage[]>([]);
	let labChatInput = $state('');
	let isLabChatLoading = $state(false);
	let labContinueIterations = $state(3);
	let labContinueFocus = $state('');
	let labChatScrollArea = $state<HTMLDivElement | null>(null);

	$effect(() => {
		if (labChatMessages.length && labChatScrollArea) {
			labChatScrollArea.scrollTop = labChatScrollArea.scrollHeight;
		}
	});

	type LabBaselineSource = 'studio' | 'saved' | 'preset' | 'experiment';
	let labBaselineSource = $state<LabBaselineSource>('studio');
	let labSelectedSavedName = $state<string>('');
	let labSelectedPreset = $state<PresetKey>('BULL_PUT_SPREAD');
	let labSelectedExpId = $state<number | null>(null);
	let labIncludeBaseline = $state<boolean>(true);
	let labFocusAreas = $state<string[]>(['deltas', 'dte', 'exit_rules', 'filters']);

	const researchGoalPresets = [
		{
			id: 'sharpe',
			label: '🎯 Sharpe Maximieren',
			prompt: 'Optimiere SPX Spreads für maximale Sharpe Ratio (> 1.5) und Glättung der Drawdowns.'
		},
		{
			id: 'drawdown',
			label: '🛡️ Crash- & Tail-Schutz',
			prompt: 'Minimiere Max Drawdown (< 8%) und schütze gegen Vol-Spikes bei Marktschocks (COVID/Volmageddon).'
		},
		{
			id: 'cagr',
			label: '📈 Rendite / CAGR Steigern',
			prompt: 'Maximiere jährliche Rendite (CAGR > 20%) durch optimierte Delta- und Strike-Wahl.'
		},
		{
			id: 'timing',
			label: '⏱️ Optimales Exit-Timing',
			prompt: 'Finde die profitabelste Kombination aus Profit Target %, Stop Loss % und Restlaufzeit (DTE Exit).'
		},
		{
			id: 'filters',
			label: '🔍 Markt- & VIX-Filter',
			prompt: 'Finde profitable Entry-Filter mit VIX-Regime (vix < 25), Trend (SMA 50/200) und Volatilität (ATR).'
		},
		{
			id: 'composite',
			label: '🧩 Kombi-Portfolio & Regime-Switch',
			prompt: 'Optimiere die Kapital-Allokation und VIX/Trend-Regime-Aktivierungsregeln der Sub-Strategien für minimalen Drawdown und maximale Sharpe Ratio.'
		}
	];

	function applyGoalPreset(prompt: string) {
		researchGoal = prompt;
	}

	function toggleFocusArea(area: string) {
		if (labFocusAreas.includes(area)) {
			if (labFocusAreas.length > 1) {
				labFocusAreas = labFocusAreas.filter((a) => a !== area);
			}
		} else {
			labFocusAreas = [...labFocusAreas, area];
		}
	}

	function sanitizeLegsForLab(rawLegs: any[]): any[] {
		return serializeLegsForConfig(rawLegs);
	}

	function getEffectiveLabBaseline() {
		if (labBaselineSource === 'saved' && labSelectedSavedName && savedStrategies[labSelectedSavedName]) {
			const s = savedStrategies[labSelectedSavedName];
			return {
				name: labSelectedSavedName,
				sourceLabel: `Gespeicherte Strategie: ${labSelectedSavedName}`,
				symbol: inferSymbolFromConfig(s) || dataSymbol,
				startDate: s.start_date || startDate,
				endDate: s.end_date || endDate,
				initialCapital: s.initial_capital ?? initialCapital,
				slippage: s.slippage ?? slippage,
				sizingMode: s.sizing_mode ?? sizingMode,
				riskPct: s.risk_pct ?? riskPct,
				fixedContracts: s.fixed_contracts ?? fixedContracts,
				marginMode: s.margin_mode ?? marginMode,
				maxMarginUsagePct: s.max_margin_usage_pct ?? maxMarginUsagePct,
				earnInterest: s.earn_interest ?? earnInterest,
				sharpeFrequency: s.sharpe_frequency ?? sharpeFrequency,
				closeOpenTradesOnEnd: s.close_open_trades_on_end ?? closeOpenTradesOnEnd,
				legs: sanitizeLegsForLab((s.legs && s.legs.length > 0) ? s.legs : legs),
				weekdays: s.entry_filters?.weekdays || weekdays,
				minUnderlyingPrice: s.entry_filters?.min_underlying_price ?? null,
				smaPeriod: s.entry_filters?.sma_period ?? 50,
				atrPeriod: s.entry_filters?.atr_period ?? 14,
				distanceToSmaAtrMin: s.entry_filters?.distance_to_sma_atr_min ?? null,
				distanceToSmaAtrMax: s.entry_filters?.distance_to_sma_atr_max ?? null,
				minEntryPremium: s.entry_filters?.min_entry_premium ?? null,
				customEntryRules: s.entry_filters?.custom_entry_rules || [],
				minDaysBetweenEntries: s.entry_filters?.min_days_between_entries ?? null,
				maxEntriesPerWeek: s.entry_filters?.max_entries_per_week ?? null,
				maxEntriesPerMonth: s.entry_filters?.max_entries_per_month ?? null,
				cooldownAfterExitDays: s.entry_filters?.cooldown_after_exit_days ?? null,
				cooldownAfterLossDays: s.entry_filters?.cooldown_after_loss_days ?? null,
				requireSignalReset: Boolean(s.entry_filters?.require_signal_reset),
				minSpotMovePctSinceLastEntry: s.entry_filters?.min_spot_move_pct_since_last_entry ?? null,
				profitTargetPct: s.exit_rules?.profit_target_pct !== undefined ? s.exit_rules.profit_target_pct : profitTargetPct,
				stopLossPct: s.exit_rules?.stop_loss_pct !== undefined ? s.exit_rules.stop_loss_pct : stopLossPct,
				dteLimit: s.exit_rules?.dte_limit !== undefined ? s.exit_rules.dte_limit : dteLimit,
				customExitRules: s.exit_rules?.custom_exit_rules || [],
				roll_rules: s.roll_rules || [],
				policyCode: s.policy_code || '',
				sub_strategies: Array.isArray(s.sub_strategies) ? s.sub_strategies : []
			};
		}

		if (labBaselineSource === 'preset') {
			let presetLegs: OptionLeg[] = [];
			let tp = 0.5;
			let sl = 2.0;
			if (labSelectedPreset === 'BULL_PUT_SPREAD') {
				presetLegs = [
					{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
					{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 30, contracts: 1 }
				];
			} else if (labSelectedPreset === 'BEAR_CALL_SPREAD') {
				presetLegs = [
					{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 },
					{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 30, contracts: 1 }
				];
			} else if (labSelectedPreset === 'IRON_CONDOR') {
				presetLegs = [
					{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
					{ action: 'BUY', option_type: 'P', mode: 'OFFSET', strike_offset: -25, target_dte: 45, contracts: 1 },
					{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.15, target_dte: 45, contracts: 1 },
					{ action: 'BUY', option_type: 'C', mode: 'OFFSET', strike_offset: 25, target_dte: 45, contracts: 1 }
				];
			} else if (labSelectedPreset === 'STRANGLE') {
				presetLegs = [
					{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 },
					{ action: 'SELL', option_type: 'C', mode: 'DELTA', target_delta: 0.16, target_dte: 45, contracts: 1 }
				];
				sl = 2.5;
			} else if (labSelectedPreset === 'NAKED_PUT') {
				presetLegs = [
					{ action: 'SELL', option_type: 'P', mode: 'DELTA', target_delta: 0.20, target_dte: 30, contracts: 1 }
				];
				sl = 2.5;
			}
			return {
				name: `Preset: ${labSelectedPreset.replace(/_/g, ' ')}`,
				sourceLabel: 'Standard-Preset',
				symbol: dataSymbol,
				startDate,
				endDate,
				initialCapital,
				slippage,
				sizingMode,
				riskPct,
				fixedContracts,
				marginMode,
				maxMarginUsagePct,
				earnInterest,
				sharpeFrequency: 'DAILY' as const,
				closeOpenTradesOnEnd: false,
				legs: sanitizeLegsForLab(presetLegs),
				weekdays,
				minUnderlyingPrice: null,
				smaPeriod: 50,
				atrPeriod: 14,
				distanceToSmaAtrMin: null,
				distanceToSmaAtrMax: null,
				minEntryPremium: null,
				customEntryRules: [],
				profitTargetPct: tp,
				stopLossPct: sl,
				dteLimit: 21,
				customExitRules: [],
				roll_rules: [],
				policyCode: '',
				sub_strategies: []
			};
		}

		if (labBaselineSource === 'experiment' && labSelectedExpId) {
			const exp = topExperiments.find((e) => (e.id ?? e.hypothesis_id) === labSelectedExpId);
			if (exp && exp.config) {
				const c = exp.config;
				return {
					name: exp.hypothesis_text?.slice(0, 45) || `Experiment #${exp.id}`,
					sourceLabel: `Leaderboard (Gen ${exp.generation ?? '?'})`,
					symbol: inferSymbolFromConfig(c) || dataSymbol,
					startDate: c.start_date || startDate,
					endDate: c.end_date || endDate,
					initialCapital: c.initial_capital ?? initialCapital,
					slippage: c.slippage ?? slippage,
					sizingMode: c.sizing_mode ?? sizingMode,
					riskPct: c.risk_pct ?? riskPct,
					fixedContracts: c.fixed_contracts ?? fixedContracts,
					marginMode: c.margin_mode ?? marginMode,
					maxMarginUsagePct: c.max_margin_usage_pct ?? maxMarginUsagePct,
					earnInterest: c.earn_interest ?? earnInterest,
					sharpeFrequency: c.sharpe_frequency ?? sharpeFrequency,
					closeOpenTradesOnEnd: c.close_open_trades_on_end ?? closeOpenTradesOnEnd,
					legs: sanitizeLegsForLab((c.legs && c.legs.length > 0) ? c.legs : legs),
					weekdays: c.entry_filters?.weekdays || weekdays,
					minUnderlyingPrice: c.entry_filters?.min_underlying_price ?? null,
					smaPeriod: c.entry_filters?.sma_period ?? 50,
					atrPeriod: c.entry_filters?.atr_period ?? 14,
					distanceToSmaAtrMin: c.entry_filters?.distance_to_sma_atr_min ?? null,
					distanceToSmaAtrMax: c.entry_filters?.distance_to_sma_atr_max ?? null,
					minEntryPremium: c.entry_filters?.min_entry_premium ?? null,
					customEntryRules: c.entry_filters?.custom_entry_rules || [],
					minDaysBetweenEntries: c.entry_filters?.min_days_between_entries ?? null,
					maxEntriesPerWeek: c.entry_filters?.max_entries_per_week ?? null,
					maxEntriesPerMonth: c.entry_filters?.max_entries_per_month ?? null,
					cooldownAfterExitDays: c.entry_filters?.cooldown_after_exit_days ?? null,
					cooldownAfterLossDays: c.entry_filters?.cooldown_after_loss_days ?? null,
					requireSignalReset: Boolean(c.entry_filters?.require_signal_reset),
					minSpotMovePctSinceLastEntry: c.entry_filters?.min_spot_move_pct_since_last_entry ?? null,
					profitTargetPct: c.exit_rules?.profit_target_pct !== undefined ? c.exit_rules.profit_target_pct : profitTargetPct,
					stopLossPct: c.exit_rules?.stop_loss_pct !== undefined ? c.exit_rules.stop_loss_pct : stopLossPct,
					dteLimit: c.exit_rules?.dte_limit !== undefined ? c.exit_rules.dte_limit : dteLimit,
					customExitRules: c.exit_rules?.custom_exit_rules || [],
					roll_rules: c.roll_rules || [],
					policyCode: c.policy_code || exp.policy_code || '',
					sub_strategies: Array.isArray(c.sub_strategies) ? c.sub_strategies : []
				};
			}
		}

		// Default: Studio (pure snapshot — safe inside $derived.by)
		const studioSubStrategies = buildSubStrategiesPayloadSnapshot();
		return {
			name: selectedSavedStrategy || (selectedPreset !== 'CUSTOM' ? selectedPreset.replace(/_/g, ' ') : 'Aktuelle Studio-Strategie'),
			sourceLabel: selectedSavedStrategy ? `Studio (Gespeichert: ${selectedSavedStrategy})` : 'Aktuelle Studio-Konfiguration',
			symbol: dataSymbol,
			startDate,
			endDate,
			initialCapital,
			slippage,
			sizingMode,
			riskPct,
			fixedContracts,
			marginMode,
			maxMarginUsagePct,
			earnInterest,
			sharpeFrequency,
			closeOpenTradesOnEnd,
			legs: sanitizeLegsForLab(legs),
			weekdays: $state.snapshot(weekdays),
			minUnderlyingPrice: parseOptionalFloat(minUnderlyingPrice),
			smaPeriod: Math.max(1, Number(smaPeriod) || 50),
			atrPeriod: Math.max(1, Number(atrPeriod) || 14),
			distanceToSmaAtrMin: parseOptionalFloat(distanceToSmaAtrMin),
			distanceToSmaAtrMax: parseOptionalFloat(distanceToSmaAtrMax),
			minEntryPremium: parseOptionalFloat(minEntryPremium),
			customEntryRules: customEntryRulesText.split('\n').map((s) => s.trim()).filter(Boolean),
			minDaysBetweenEntries: parseOptionalInt(minDaysBetweenEntries),
			maxEntriesPerWeek: parseOptionalInt(maxEntriesPerWeek),
			maxEntriesPerMonth: parseOptionalInt(maxEntriesPerMonth),
			cooldownAfterExitDays: parseOptionalInt(cooldownAfterExitDays),
			cooldownAfterLossDays: parseOptionalInt(cooldownAfterLossDays),
			requireSignalReset: Boolean(requireSignalReset),
			minSpotMovePctSinceLastEntry: parseOptionalFloat(minSpotMovePctSinceLastEntry),
			profitTargetPct: parseOptionalFloat(profitTargetPct),
			stopLossPct: parseOptionalFloat(stopLossPct),
			dteLimit: dteLimit === null || dteLimit === undefined ? null : Math.max(0, Number(dteLimit)),
			customExitRules: customExitRulesText.split('\n').map((s) => s.trim()).filter(Boolean),
			roll_rules: buildRollRules(),
			policyCode,
			sub_strategies: studioSubStrategies
		};
	}

	let effectiveBaseline = $derived.by(() => getEffectiveLabBaseline());

	$effect(() => {
		const keys = Object.keys(savedStrategies);
		if (keys.length > 0 && (!labSelectedSavedName || !savedStrategies[labSelectedSavedName])) {
			labSelectedSavedName = keys[0];
		}
	});

	$effect(() => {
		if (topExperiments.length > 0 && labSelectedExpId === null) {
			labSelectedExpId = topExperiments[0].id ?? topExperiments[0].hypothesis_id;
		}
	});

	function loadLabBaselineIntoStudio() {
		const b = getEffectiveLabBaseline();
		applyConfigObjectToStudio(
			{
				symbol: b.symbol,
				start_date: b.startDate,
				end_date: b.endDate,
				initial_capital: b.initialCapital,
				slippage: b.slippage,
				sizing_mode: b.sizingMode,
				risk_pct: b.riskPct,
				fixed_contracts: b.fixedContracts,
				margin_mode: b.marginMode,
				max_margin_usage_pct: b.maxMarginUsagePct,
				earn_interest: b.earnInterest,
				sharpe_frequency: b.sharpeFrequency,
				close_open_trades_on_end: b.closeOpenTradesOnEnd,
				legs: b.legs,
				entry_filters: {
					weekdays: b.weekdays,
					min_underlying_price: b.minUnderlyingPrice,
					sma_period: b.smaPeriod,
					atr_period: b.atrPeriod,
					distance_to_sma_atr_min: b.distanceToSmaAtrMin,
					distance_to_sma_atr_max: b.distanceToSmaAtrMax,
					min_entry_premium: b.minEntryPremium,
					custom_entry_rules: b.customEntryRules,
					min_days_between_entries: b.minDaysBetweenEntries ?? null,
					max_entries_per_week: b.maxEntriesPerWeek ?? null,
					max_entries_per_month: b.maxEntriesPerMonth ?? null,
					cooldown_after_exit_days: b.cooldownAfterExitDays ?? null,
					cooldown_after_loss_days: b.cooldownAfterLossDays ?? null,
					require_signal_reset: Boolean(b.requireSignalReset),
					min_spot_move_pct_since_last_entry: b.minSpotMovePctSinceLastEntry ?? null
				},
				exit_rules: {
					profit_target_pct: b.profitTargetPct,
					stop_loss_pct: b.stopLossPct,
					dte_limit: b.dteLimit,
					custom_exit_rules: b.customExitRules
				},
				roll_rules: b.roll_rules,
				sub_strategies: b.sub_strategies || []
			},
			{ resetMissingAdvanced: true }
		);
		policyCode = b.policyCode || '';
		if (policyCode) {
			showPolicyEditor = true;
			validatePolicyCode();
		} else {
			policyValidationStatus = null;
		}
		selectedPreset = 'CUSTOM';
		switchTab('studio');
	}

	function setMutationAsBaseline(r: any) {
		loadExperimentIntoStudio({ hypothesis_text: r.hypothesis, config: r.config, policy_code: r.policy_code });
		labBaselineSource = 'studio';
		sweepStatus = `Mutation aus Gen ${r.iteration} als neue Ausgangsbasis gesetzt!`;
	}

	function parseMaybeJson(val: unknown): unknown {
		if (typeof val === 'string') {
			const trimmed = val.trim();
			if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
				try {
					const parsed = JSON.parse(trimmed);
					if (parsed !== null && typeof parsed === 'object') {
						return parsed;
					}
				} catch {
					// Not valid JSON
				}
			}
		}
		return val;
	}

	function isPlainObject(val: unknown): val is Record<string, unknown> {
		return val !== null && typeof val === 'object' && !Array.isArray(val);
	}

	function deepEqualValues(a: unknown, b: unknown): boolean {
		const na = parseMaybeJson(a);
		const nb = parseMaybeJson(b);
		if (Object.is(na, nb)) return true;
		if (typeof na !== typeof nb || na === null || nb === null) return false;
		if (Array.isArray(na) && Array.isArray(nb)) {
			if (na.length !== nb.length) return false;
			return na.every((item, idx) => deepEqualValues(item, nb[idx]));
		}
		if (isPlainObject(na) && isPlainObject(nb)) {
			const keysA = Object.keys(na);
			const keysB = Object.keys(nb);
			if (keysA.length !== keysB.length) return false;
			return keysA.every((k) => k in nb && deepEqualValues(na[k], nb[k]));
		}
		return false;
	}

	type MutationDiffEntry = {
		path: string;
		oldVal?: unknown;
		newVal: unknown;
		removed?: boolean;
	};

	function collectMinimalDiffs(oldRaw: unknown, newRaw: unknown, path: string, out: MutationDiffEntry[]) {
		const oldVal = parseMaybeJson(oldRaw);
		const newVal = parseMaybeJson(newRaw);
		if (deepEqualValues(oldVal, newVal)) return;

		if (isPlainObject(oldVal) && isPlainObject(newVal)) {
			for (const k of Object.keys(newVal)) {
				const nextPath = path ? `${path}.${k}` : k;
				if (!(k in oldVal)) {
					if (newVal[k] !== null && newVal[k] !== undefined) {
						out.push({ path: nextPath, newVal: newVal[k] });
					}
				} else if (!deepEqualValues(oldVal[k], newVal[k])) {
					collectMinimalDiffs(oldVal[k], newVal[k], nextPath, out);
				}
			}
			for (const k of Object.keys(oldVal)) {
				if (!(k in newVal) && oldVal[k] !== null && oldVal[k] !== undefined) {
					const nextPath = path ? `${path}.${k}` : k;
					out.push({ path: nextPath, oldVal: oldVal[k], newVal: undefined, removed: true });
				}
			}
			return;
		}

		if (Array.isArray(oldVal) && Array.isArray(newVal) && oldVal.length === newVal.length) {
			for (let i = 0; i < newVal.length; i++) {
				if (!deepEqualValues(oldVal[i], newVal[i])) {
					const itemObj = newVal[i];
					const label = isPlainObject(itemObj) && typeof itemObj.name === 'string' && itemObj.name
						? `${i}:${itemObj.name}`
						: `${i}`;
					collectMinimalDiffs(oldVal[i], newVal[i], `${path}[${label}]`, out);
				}
			}
			return;
		}

		out.push({ path, oldVal, newVal });
	}

	function getDisplayMutations(r: any): MutationDiffEntry[] {
		const parentRun = r?.parent_run_id !== null && r?.parent_run_id !== undefined
			? sweepResults.find((item) => item?.run_id !== undefined && item?.run_id !== null && Number(item.run_id) === Number(r.parent_run_id))
			: null;
		const parentCfg = parentRun?.config && typeof parentRun.config === 'object' ? parentRun.config : null;
		const currentCfg = r?.config && typeof r.config === 'object' ? r.config : null;

		const out: MutationDiffEntry[] = [];
		if (parentCfg && currentCfg) {
			collectMinimalDiffs(parentCfg, currentCfg, '', out);
			return out;
		}

		if (!r?.mutations || typeof r.mutations !== 'object') return [];
		for (const [key, val] of Object.entries(r.mutations)) {
			out.push({ path: key, newVal: val });
		}
		return out;
	}

	function formatMutationValue(val: unknown): { isJson: boolean; text: string } {
		if (val !== null && typeof val === 'object') {
			try {
				return { isJson: true, text: JSON.stringify(val, null, 2) };
			} catch {
				return { isJson: false, text: String(val) };
			}
		}
		if (typeof val === 'string') {
			const trimmed = val.trim();
			if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
				try {
					const parsed = JSON.parse(trimmed);
					if (parsed !== null && typeof parsed === 'object') {
						return { isJson: true, text: JSON.stringify(parsed, null, 2) };
					}
				} catch {
					// Not valid JSON; render as plain string
				}
			}
		}
		return { isJson: false, text: String(val) };
	}

	function getParentRunLabel(parentRunId: number | string | null | undefined): string | null {
		if (parentRunId === null || parentRunId === undefined || parentRunId === '') return null;
		const numId = Number(parentRunId);
		const parent = sweepResults.find((item) => item?.run_id !== undefined && item?.run_id !== null && Number(item.run_id) === numId);
		if (parent && parent.iteration !== undefined && parent.iteration !== null) {
			return `Run #${parentRunId} (Gen ${parent.iteration})`;
		}
		return `Run #${parentRunId}`;
	}

	function stopLabPolling() {
		if (sweepPollTimer !== null) {
			clearInterval(sweepPollTimer);
			sweepPollTimer = null;
		}
	}

	function startLabPolling() {
		if (sweepPollTimer !== null) return;
		sweepPollTimer = setInterval(() => {
			loadLatestLabRun();
		}, 1500);
	}

	function applyLabSnapshot(snap: any) {
		if (!snap) return;
		const wasRunning = isSweeping;
		const nextStatus = (snap.status || 'IDLE') as typeof sweepRunStatus;
		const nextRunning = nextStatus === 'RUNNING';

		sweepRunStatus = nextStatus;
		sweepSessionId = snap.session_id || null;
		sweepGoalPrompt = snap.goal_prompt || null;
		sweepStartedAt = snap.started_at || null;
		sweepFinishedAt = snap.finished_at || null;
		if (snap.status_text) {
			sweepStatus = snap.status_text;
		} else if (nextStatus === 'IDLE') {
			sweepStatus = 'Bereit';
		}
		if (Array.isArray(snap.logs)) {
			sweepLogs = snap.logs;
		}
		if (Array.isArray(snap.results)) {
			sweepResults = snap.results;
		}
		if (Array.isArray(snap.chat_messages) && !isLabChatLoading) {
			labChatMessages = snap.chat_messages.map((m: any) => ({
				id: m.id,
				role: m.role,
				text: m.text || m.content || '',
				content: m.content || m.text || '',
				suggested_follow_up: m.suggested_follow_up || null,
				created_at: m.created_at
			}));
		}

		isSweeping = nextRunning;
		if (nextRunning) {
			startLabPolling();
		} else {
			stopLabPolling();
			if (wasRunning && nextStatus === 'COMPLETED') {
				loadTopExperiments();
				loadKnowledgeBase();
			}
		}
	}

	async function loadLatestLabRun() {
		try {
			const res = await fetch('/api/research/sweep/latest');
			if (!res.ok) return;
			const snap = await res.json();
			applyLabSnapshot(snap);
		} catch (e) {
			console.warn('Could not load latest lab sweep:', e);
		}
	}

	async function stopSweep() {
		sweepStatus = 'Forschung wird abgebrochen...';
		try {
			await fetch('/api/research/sweep/stop', { method: 'POST' });
		} catch (e) {
			console.warn('Could not stop sweep:', e);
		}
		await loadLatestLabRun();
	}

	async function startSweepWebSocket() {
		isSweeping = true;
		sweepRunStatus = 'RUNNING';
		sweepLogs = [];
		sweepResults = [];
		labChatMessages = [];
		labContinueFocus = '';
		sweepStatus = 'Starte Hintergrund-Forschung...';

		const baselineCfg = getEffectiveLabBaseline();
		const basePayload = {
			strategy_name: baselineCfg.name,
			symbol: baselineCfg.symbol,
			start_date: baselineCfg.startDate,
			end_date: baselineCfg.endDate,
			initial_capital: baselineCfg.initialCapital,
			slippage: baselineCfg.slippage,
			sizing_mode: baselineCfg.sizingMode,
			risk_pct: baselineCfg.riskPct,
			fixed_contracts: baselineCfg.fixedContracts,
			margin_mode: baselineCfg.marginMode,
			max_margin_usage_pct: baselineCfg.maxMarginUsagePct,
			earn_interest: baselineCfg.earnInterest,
			sharpe_frequency: baselineCfg.sharpeFrequency,
			close_open_trades_on_end: baselineCfg.closeOpenTradesOnEnd,
			index_file_path: `historical_data/${baselineCfg.symbol}/${baselineCfg.symbol.toLowerCase()}_index_history.parquet`,
			options_dir: `historical_data/${baselineCfg.symbol}/parquet`,
			legs: sanitizeLegsForLab(baselineCfg.legs),
			entry_filters: {
				weekdays: baselineCfg.weekdays,
				min_underlying_price: baselineCfg.minUnderlyingPrice,
				sma_period: baselineCfg.smaPeriod,
				atr_period: baselineCfg.atrPeriod,
				distance_to_sma_atr_min: baselineCfg.distanceToSmaAtrMin,
				distance_to_sma_atr_max: baselineCfg.distanceToSmaAtrMax,
				min_entry_premium: baselineCfg.minEntryPremium,
				custom_entry_rules: baselineCfg.customEntryRules,
				min_days_between_entries: baselineCfg.minDaysBetweenEntries ?? null,
				max_entries_per_week: baselineCfg.maxEntriesPerWeek ?? null,
				max_entries_per_month: baselineCfg.maxEntriesPerMonth ?? null,
				cooldown_after_exit_days: baselineCfg.cooldownAfterExitDays ?? null,
				cooldown_after_loss_days: baselineCfg.cooldownAfterLossDays ?? null,
				require_signal_reset: Boolean(baselineCfg.requireSignalReset),
				min_spot_move_pct_since_last_entry: baselineCfg.minSpotMovePctSinceLastEntry ?? null
			},
			exit_rules: {
				profit_target_pct: baselineCfg.profitTargetPct,
				stop_loss_pct: baselineCfg.stopLossPct,
				dte_limit: baselineCfg.dteLimit,
				custom_exit_rules: baselineCfg.customExitRules
			},
			roll_rules: baselineCfg.roll_rules || [],
			policy_code: baselineCfg.policyCode ? baselineCfg.policyCode : undefined,
			sub_strategies: baselineCfg.sub_strategies || []
		};

		try {
			const res = await fetch('/api/research/sweep/start', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					goal_prompt: researchGoal,
					max_iterations: maxIterations,
					include_baseline: labIncludeBaseline,
					focus_areas: labFocusAreas,
					base_config: basePayload
				})
			});
			if (res.status === 409) {
				await loadLatestLabRun();
				return;
			}
			if (!res.ok) {
				const errText = await res.text();
				sweepStatus = `Fehler beim Starten: ${errText}`;
				isSweeping = false;
				sweepRunStatus = 'ERROR';
				return;
			}
			const snap = await res.json();
			applyLabSnapshot(snap);
		} catch (e: any) {
			sweepStatus = `Netzwerkfehler beim Starten: ${e?.message || e}`;
			isSweeping = false;
			sweepRunStatus = 'ERROR';
		}
	}

	async function continueSweep(customFocus?: string) {
		if (!sweepSessionId || isSweeping) return;
		const effectiveFocus = (customFocus !== undefined ? customFocus : labContinueFocus).trim();
		isSweeping = true;
		sweepRunStatus = 'RUNNING';
		sweepStatus = `Setze Forschung fort (+${labContinueIterations} Generationen)...`;

		try {
			const res = await fetch('/api/research/sweep/continue', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					session_id: sweepSessionId,
					additional_iterations: labContinueIterations,
					follow_up_goal: effectiveFocus || null,
					focus_areas: labFocusAreas
				})
			});
			if (res.status === 409) {
				await loadLatestLabRun();
				return;
			}
			if (!res.ok) {
				const errText = await res.text();
				sweepStatus = `Fehler beim Fortsetzen: ${errText}`;
				isSweeping = false;
				return;
			}
			labContinueFocus = '';
			const snap = await res.json();
			applyLabSnapshot(snap);
		} catch (e: any) {
			sweepStatus = `Netzwerkfehler beim Fortsetzen: ${e?.message || e}`;
			isSweeping = false;
		}
	}

	async function sendLabChatMessage(presetMsg?: string) {
		const rawMsg = presetMsg !== undefined ? presetMsg : labChatInput;
		const userMsg = rawMsg.trim();
		if (!userMsg || isLabChatLoading || !sweepSessionId) return;

		if (presetMsg === undefined) {
			labChatInput = '';
		}
		isLabChatLoading = true;
		labChatMessages.push({ role: 'user', text: userMsg, content: userMsg });

		try {
			const res = await fetch(`/api/research/sweep/${encodeURIComponent(sweepSessionId)}/chat`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ message: userMsg })
			});
			if (!res.ok) {
				const errText = await res.text();
				labChatMessages.push({
					role: 'assistant',
					text: `⚠️ Fehler beim Senden der Nachricht: ${errText}`
				});
			} else {
				const data = await res.json();
				if (Array.isArray(data.messages)) {
					labChatMessages = data.messages.map((m: any) => ({
						id: m.id,
						role: m.role,
						text: m.text || m.content || '',
						content: m.content || m.text || '',
						suggested_follow_up: m.suggested_follow_up || null,
						created_at: m.created_at
					}));
				} else if (data.reply) {
					labChatMessages.push({
						role: 'assistant',
						text: data.reply,
						content: data.reply,
						suggested_follow_up: data.suggested_follow_up || null
					});
				}
			}
		} catch (e: any) {
			labChatMessages.push({
				role: 'assistant',
				text: `⚠️ Netzwerkfehler im Labor-Chat: ${e?.message || e}`
			});
		} finally {
			isLabChatLoading = false;
		}
	}

	// Experiments Leaderboard State
	let topExperiments = $state<any[]>([]);
	let isLeaderboardLoading = $state(false);
	let mobileLeaderboardFiltersOpen = $state(false);
	let selectedSort = $state('sharpe_ratio');
	let leaderboardSource = $state<'all' | 'lab' | 'external' | 'studio'>('all');
	let leaderboardBestOnly = $state(false);
	let leaderboardLimit = $state(50);
	let leaderboardStrategy = $state('all');
	let leaderboardPeriodPreset = $state('all');
	let leaderboardStartDate = $state('');
	let leaderboardEndDate = $state('');
	let leaderboardMinDays = $state(0);
	let expandedExpId = $state<number | string | null>(null);
	let copiedExpId = $state<number | string | null>(null);
	let activeLeaderboardFilterCount = $derived(
		(leaderboardPeriodPreset !== 'all' ? 1 : 0) +
			(leaderboardStartDate || leaderboardEndDate ? 1 : 0) +
			(leaderboardMinDays > 0 ? 1 : 0) +
			(leaderboardStrategy !== 'all' ? 1 : 0) +
			(leaderboardSource !== 'all' ? 1 : 0) +
			(leaderboardBestOnly ? 1 : 0)
	);
	let lineageCache = $state<Record<string, any[]>>({});
	let lineageLoading = $state<Record<string, boolean>>({});
	let selectedCompareRunIds = $state<number[]>([]);
	let isCompareMatrixOpen = $state(true);
	let regimeLoadingMap = $state<Record<number, boolean>>({});
	let isLeaderboardChatOpen = $state(false);
	let leaderboardChatMessages = $state<{ role: 'user' | 'assistant'; text: string; mode?: string }[]>([]);
	let leaderboardChatInput = $state('');
	let isLeaderboardChatLoading = $state(false);
	let leaderboardChatScrollArea = $state<HTMLDivElement | null>(null);
	let selectedCompareRuns = $derived(
		selectedCompareRunIds
			.map((id) => topExperiments.find((e) => Number(e.run_id) === Number(id)))
			.filter(Boolean)
	);
	let healthStatus = $state<{ status: string; agent_live: boolean; model: string; agent_last_error: string | null } | null>(null);

	// Knowledge Base (LLM-Wiki) State
	let kbEntries = $state<any[]>([]);
	let isKbLoading = $state(false);
	let mobileKbFiltersOpen = $state(false);
	let kbStrategies = $state<{ slug: string; label: string }[]>([
		{ slug: '_global', label: 'Global (Cross-Strategy)' },
		{ slug: 'naked_put', label: 'Naked Put' },
		{ slug: 'put_credit_spread', label: 'Put Credit Spread' },
		{ slug: 'call_credit_spread', label: 'Call Credit Spread' },
		{ slug: 'iron_condor', label: 'Iron Condor' },
		{ slug: 'short_strangle', label: 'Short Strangle' },
		{ slug: '112_trade', label: '1-1-2 Trade' },
		{ slug: 'ratio_spread', label: 'Ratio Spread' },
		{ slug: 'composite', label: 'Composite Strategy' },
		{ slug: 'custom', label: 'Custom Strategy' }
	]);
	let kbDomains = $state<{ slug: string; label: string }[]>([
		{ slug: '00_strategy_general', label: '00 Strategy General & Playbooks' },
		{ slug: '01_setup_and_legs', label: '01 Setup & Legs' },
		{ slug: '02_entry_and_filters', label: '02 Entry & Filters' },
		{ slug: '03_exit_and_rolling', label: '03 Exit & Rolling' },
		{ slug: '04_sizing_and_risk', label: '04 Sizing & Risk' },
		{ slug: '05_regime_and_stress', label: '05 Regime & Stress' },
		{ slug: '06_custom_policy', label: '06 Custom Policy' },
		{ slug: '07_multi_factor', label: '07 Multi-Factor' }
	]);
	let kbSelectedStrategy = $state('all');
	let kbSelectedDomain = $state('all');
	let kbSelectedCategory = $state('all');
	let kbSelectedBucket = $state('all');
	let kbSearchQuery = $state('');
	let activeKbFilterCount = $derived(
		(kbSearchQuery.trim() ? 1 : 0) +
			(kbSelectedStrategy !== 'all' ? 1 : 0) +
			(kbSelectedCategory !== 'all' ? 1 : 0) +
			(kbSelectedBucket !== 'all' ? 1 : 0) +
			(kbSelectedDomain !== 'all' ? 1 : 0)
	);
	let activeCustomRulesCount = $derived(
		customEntryRulesText.split('\n').map((s) => s.trim()).filter(Boolean).length +
			customExitRulesText.split('\n').map((s) => s.trim()).filter(Boolean).length
	);
	let kbSelectedEntry = $state<any | null>(null);
	let kbDomainIndexMd = $state('');
	let kbShowRawIndex = $state(false);
	let kbIsEditing = $state(false);
	let kbCreateCategory = $state<'hypotheses' | 'insights' | null>(null);
	let kbEditSaving = $state(false);
	let kbEditDeleting = $state(false);
	let kbActionError = $state('');
	let kbEditForm = $state({
		title: '',
		strategy: 'naked_put',
		primary_domain: '00_strategy_general',
		secondary_domains: '',
		related_strategies: '',
		tested_scope: '',
		key_finding: '',
		failure_reason: '',
		supporting_runs: '',
		contradicting_runs: '',
		untested_blindspots: '',
		open_questions: '',
		derived_from: '',
		insight_type: 'RULE',
		supporting_runs_count: 0,
		boundary_conditions: '',
		body: ''
	});

	function parseCsvList(val: string): string[] {
		return val
			.split(',')
			.map((s) => s.trim())
			.filter(Boolean);
	}

	function parseLineList(val: string): string[] {
		return val
			.split('\n')
			.map((s) => s.trim())
			.filter(Boolean);
	}

	function parseIntList(val: string): number[] {
		return val
			.split(',')
			.map((s) => parseInt(s.trim(), 10))
			.filter((n) => !Number.isNaN(n));
	}

	function selectKnowledgeEntry(entry: any) {
		kbSelectedEntry = entry;
		kbIsEditing = false;
		kbCreateCategory = null;
		kbActionError = '';
	}

	function startCreateKnowledgeEntry(category: 'hypotheses' | 'insights' = 'hypotheses') {
		kbShowRawIndex = false;
		kbActionError = '';
		kbCreateCategory = category;
		kbIsEditing = true;
		const defaultStrategy =
			kbSelectedStrategy !== 'all'
				? kbSelectedStrategy
				: (kbStrategies.find((s) => s.slug === 'naked_put')?.slug || kbStrategies[0]?.slug || 'naked_put');
		const defaultDomain =
			kbSelectedDomain !== 'all'
				? kbSelectedDomain
				: (kbDomains.find((d) => d.slug === '00_strategy_general')?.slug || kbDomains[0]?.slug || '00_strategy_general');
		kbEditForm = {
			title: '',
			strategy: defaultStrategy,
			primary_domain: defaultDomain,
			secondary_domains: '',
			related_strategies: '',
			tested_scope: '',
			key_finding: '',
			failure_reason: '',
			supporting_runs: '',
			contradicting_runs: '',
			untested_blindspots: '',
			open_questions: '',
			derived_from: '',
			insight_type: 'RULE',
			supporting_runs_count: 0,
			boundary_conditions: '',
			body: ''
		};
	}

	function startEditKnowledgeEntry() {
		if (!kbSelectedEntry) return;
		kbShowRawIndex = false;
		kbActionError = '';
		kbCreateCategory = null;
		kbEditForm = {
			title: kbSelectedEntry.title || '',
			strategy: kbSelectedEntry.strategy || 'naked_put',
			primary_domain: kbSelectedEntry.primary_domain || '00_strategy_general',
			secondary_domains: (kbSelectedEntry.secondary_domains || []).join(', '),
			related_strategies: (kbSelectedEntry.related_strategies || []).join(', '),
			tested_scope: kbSelectedEntry.tested_scope || '',
			key_finding: kbSelectedEntry.key_finding || '',
			failure_reason: kbSelectedEntry.failure_reason || '',
			supporting_runs: (kbSelectedEntry.supporting_runs || []).join(', '),
			contradicting_runs: (kbSelectedEntry.contradicting_runs || []).join(', '),
			untested_blindspots: (kbSelectedEntry.untested_blindspots || []).join('\n'),
			open_questions: (kbSelectedEntry.open_questions || []).join('\n'),
			derived_from: (kbSelectedEntry.derived_from || []).join(', '),
			insight_type: kbSelectedEntry.insight_type || 'RULE',
			supporting_runs_count: Number(kbSelectedEntry.supporting_runs_count || 0),
			boundary_conditions: kbSelectedEntry.boundary_conditions || '',
			body: kbSelectedEntry.body || ''
		};
		kbIsEditing = true;
	}

	function cancelEditKnowledgeEntry() {
		kbIsEditing = false;
		kbCreateCategory = null;
		kbActionError = '';
	}

	async function saveKnowledgeEntry() {
		if ((!kbSelectedEntry && !kbCreateCategory) || kbEditSaving) return;
		if (!kbEditForm.title.trim()) {
			kbActionError = 'Titel darf nicht leer sein.';
			return;
		}
		kbEditSaving = true;
		kbActionError = '';
		try {
			const isCreating = kbCreateCategory !== null;
			const isHypothesis = isCreating
				? kbCreateCategory === 'hypotheses'
				: kbSelectedEntry.category === 'hypotheses';
			const entryIdPayload = isCreating ? null : kbSelectedEntry.id;
			const url = isHypothesis ? '/api/knowledge/hypothesis' : '/api/knowledge/insight';
			const payload = isHypothesis
				? {
						entry_id: entryIdPayload,
						strategy: kbEditForm.strategy,
						title: kbEditForm.title.trim(),
						primary_domain: kbEditForm.primary_domain,
						secondary_domains: parseCsvList(kbEditForm.secondary_domains),
						related_strategies: parseCsvList(kbEditForm.related_strategies),
						supporting_runs: parseIntList(kbEditForm.supporting_runs),
						contradicting_runs: parseIntList(kbEditForm.contradicting_runs),
						tested_scope: kbEditForm.tested_scope.trim(),
						key_finding: kbEditForm.key_finding.trim(),
						failure_reason: kbEditForm.failure_reason.trim() || null,
						untested_blindspots: parseLineList(kbEditForm.untested_blindspots),
						open_questions: parseLineList(kbEditForm.open_questions),
						body: kbEditForm.body,
						replace_fields: true
					}
				: {
						entry_id: entryIdPayload,
						strategy: kbEditForm.strategy,
						title: kbEditForm.title.trim(),
						derived_from: parseCsvList(kbEditForm.derived_from),
						primary_domain: kbEditForm.primary_domain,
						secondary_domains: parseCsvList(kbEditForm.secondary_domains),
						related_strategies: parseCsvList(kbEditForm.related_strategies),
						insight_type: kbEditForm.insight_type.trim() || 'RULE',
						supporting_runs_count: Math.max(0, Number(kbEditForm.supporting_runs_count) || 0),
						tested_scope: kbEditForm.tested_scope.trim(),
						boundary_conditions: kbEditForm.boundary_conditions.trim(),
						body: kbEditForm.body,
						replace_fields: true
					};

			const res = await fetch(url, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				throw new Error(data.detail || `HTTP ${res.status}`);
			}
			if (data.entry) {
				kbSelectedEntry = data.entry;
				if (data.entry.domain_index_markdown) {
					kbDomainIndexMd = data.entry.domain_index_markdown;
				}
			}
			kbIsEditing = false;
			kbCreateCategory = null;
			await loadKnowledgeBase();
		} catch (e: any) {
			kbActionError = e?.message || 'Speichern fehlgeschlagen.';
		} finally {
			kbEditSaving = false;
		}
	}

	async function deleteKnowledgeEntry() {
		if (!kbSelectedEntry || kbEditDeleting) return;
		const entryId = kbSelectedEntry.id;
		const title = kbSelectedEntry.title || entryId;
		const referencingIds = kbEntries
			.filter(
				(e: any) =>
					e.id !== entryId &&
					Array.isArray(e.derived_from) &&
					e.derived_from.some((refId: string) => String(refId).toUpperCase() === String(entryId).toUpperCase())
			)
			.map((e: any) => e.id);
		const refWarning =
			referencingIds.length > 0
				? `\n\nHinweis: Folgende Insights verweisen aktuell auf ${entryId} und werden im Frontmatter bereinigt: ${referencingIds.join(', ')}`
				: '';
		if (
			typeof window !== 'undefined' &&
			!window.confirm(`Eintrag ${entryId} ("${title}") wirklich endgültig löschen?${refWarning}`)
		) {
			return;
		}
		kbEditDeleting = true;
		kbActionError = '';
		try {
			const res = await fetch(`/api/knowledge/entry/${encodeURIComponent(entryId)}`, {
				method: 'DELETE'
			});
			const data = await res.json().catch(() => ({}));
			if (!res.ok) {
				throw new Error(data.detail || `HTTP ${res.status}`);
			}
			kbIsEditing = false;
			kbSelectedEntry = null;
			await loadKnowledgeBase();
		} catch (e: any) {
			kbActionError = e?.message || 'Löschen fehlgeschlagen.';
		} finally {
			kbEditDeleting = false;
		}
	}

	async function loadKnowledgeBase() {
		isKbLoading = true;
		try {
			const params = new URLSearchParams({
				strategy: kbSelectedStrategy,
				domain: kbSelectedDomain,
				category: kbSelectedCategory,
				bucket: kbSelectedBucket
			});
			if (kbSearchQuery.trim()) {
				params.set('query', kbSearchQuery.trim());
			}
			const res = await fetch(`/api/knowledge?${params.toString()}`);
			if (res.ok) {
				const data = await res.json();
				kbEntries = data.entries || [];
				if (data.strategies?.length) kbStrategies = data.strategies;
				if (data.domains?.length) kbDomains = data.domains;
				kbDomainIndexMd = data.domain_index_markdown || '';
				if (kbSelectedEntry) {
					const updated = kbEntries.find((e: any) => e.id === kbSelectedEntry.id);
					if (updated) kbSelectedEntry = updated;
				} else if (kbEntries.length > 0) {
					kbSelectedEntry = kbEntries[0];
				}
			}
		} catch (e) {
			console.warn('Could not load knowledge base:', e);
		} finally {
			isKbLoading = false;
		}
	}

	async function openKnowledgeEntry(entryId: string) {
		if (!entryId) return;
		kbIsEditing = false;
		kbActionError = '';
		kbSelectedStrategy = 'all';
		kbSelectedDomain = 'all';
		kbSelectedCategory = 'all';
		kbSelectedBucket = 'all';
		kbSearchQuery = '';
		switchTab('knowledge');
		try {
			const res = await fetch(`/api/knowledge/entry/${encodeURIComponent(entryId)}`);
			if (res.ok) {
				const detail = await res.json();
				kbSelectedEntry = detail;
				if (detail.domain_index_markdown) {
					kbDomainIndexMd = detail.domain_index_markdown;
				}
			} else if (res.status === 404) {
				kbActionError = `Eintrag ${entryId} wurde nicht gefunden (evtl. gelöscht).`;
			} else {
				kbActionError = `Eintrag ${entryId} konnte nicht geladen werden (HTTP ${res.status}).`;
			}
		} catch (e) {
			console.warn('Could not open knowledge entry:', e);
			kbActionError = `Eintrag ${entryId} konnte nicht geladen werden.`;
		}
	}

	function switchTab(tab: 'studio' | 'lab' | 'experiments' | 'knowledge' | 'data') {
		activeTab = tab;
		if (typeof window !== 'undefined') {
			try {
				localStorage.setItem('antigravity_active_tab', tab);
				history.replaceState(null, '', `#${tab}`);
			} catch (_) {}
		}
		if (tab === 'data') {
			loadDataStatus();
		} else if (tab === 'experiments') {
			loadTopExperiments();
		} else if (tab === 'knowledge') {
			loadKnowledgeBase();
		} else if (tab === 'lab') {
			loadLatestLabRun();
		}
	}

	function onSymbolChange(newSym: string) {
		dataSymbol = newSym;
		if (typeof window !== 'undefined') {
			try {
				localStorage.setItem('antigravity_data_symbol', newSym);
			} catch (_) {}
		}
		loadDataStatus(newSym);
	}

	async function loadHealthStatus() {
		try {
			const res = await fetch('/api/health');
			if (res.ok) {
				healthStatus = await res.json();
			}
		} catch (e) {
			console.warn('Could not load /api/health:', e);
		}
	}

	onMount(() => {
		if (typeof window !== 'undefined') {
			try {
				const hashTab = window.location.hash.replace('#', '');
				const savedTab = localStorage.getItem('antigravity_active_tab');
				const validTabs = ['studio', 'lab', 'experiments', 'knowledge', 'data'];
				const initialTab = validTabs.includes(hashTab)
					? (hashTab as any)
					: validTabs.includes(savedTab || '')
					? (savedTab as any)
					: 'studio';
				activeTab = initialTab;

				const savedSymbol = localStorage.getItem('antigravity_data_symbol');
				if (savedSymbol && savedSymbol.trim()) {
					dataSymbol = savedSymbol.trim().toUpperCase();
				}
			} catch (_) {}
		}
		loadHealthStatus();
		loadTopExperiments();
		loadKnowledgeBase();
		loadSavedStrategies();
		loadDataStatus(dataSymbol);
		loadLatestBacktest();
		loadLatestLabRun();

		const handleVisibilityChange = () => {
			if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
				loadLatestLabRun();
			}
		};
		if (typeof document !== 'undefined') {
			document.addEventListener('visibilitychange', handleVisibilityChange);
		}
		return () => {
			stopLabPolling();
			if (typeof document !== 'undefined') {
				document.removeEventListener('visibilitychange', handleVisibilityChange);
			}
		};
	});

	async function loadTopExperiments() {
		isLeaderboardLoading = true;
		try {
			const params = new URLSearchParams({
				metric: selectedSort,
				limit: String(leaderboardLimit),
				source: leaderboardSource,
				best_only: String(leaderboardBestOnly),
				strategy: leaderboardStrategy
			});
			if (leaderboardStartDate) params.set('start_date', leaderboardStartDate);
			if (leaderboardEndDate) params.set('end_date', leaderboardEndDate);
			if (leaderboardMinDays > 0) params.set('min_days', String(leaderboardMinDays));

			const res = await fetch(`/api/experiments/top?${params.toString()}`);
			if (res.ok) {
				topExperiments = await res.json();
			}
		} catch (e) {
			console.warn('Backend not yet reachable on static build:', e);
		} finally {
			isLeaderboardLoading = false;
		}
	}

	function handlePeriodPresetChange(preset: string) {
		leaderboardPeriodPreset = preset;
		if (preset === 'all') {
			leaderboardStartDate = '';
			leaderboardEndDate = '';
		} else if (preset === '2024') {
			leaderboardStartDate = '2024-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === '2023') {
			leaderboardStartDate = '2023-01-01';
			leaderboardEndDate = '2023-12-31';
		} else if (preset === 'last3y') {
			leaderboardStartDate = '2022-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === 'last5y') {
			leaderboardStartDate = '2020-01-01';
			leaderboardEndDate = '2024-12-31';
		} else if (preset === 'full') {
			leaderboardStartDate = '2010-01-01';
			leaderboardEndDate = '2025-12-31';
		}
		loadTopExperiments();
	}

	function handleCustomDateInput() {
		leaderboardPeriodPreset = 'custom';
		loadTopExperiments();
	}

	function resetLeaderboardFilters() {
		leaderboardPeriodPreset = 'all';
		leaderboardStartDate = '';
		leaderboardEndDate = '';
		leaderboardMinDays = 0;
		leaderboardStrategy = 'all';
		leaderboardSource = 'all';
		leaderboardBestOnly = false;
		loadTopExperiments();
	}

	function formatCreatedAt(val?: string | null): string {
		if (!val) return '';
		const iso = val.includes('T') ? val : `${val.replace(' ', 'T')}Z`;
		const dt = new Date(iso);
		if (Number.isNaN(dt.getTime())) return val;
		return dt.toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' });
	}

	async function fetchHypothesisLineage(hypothesisId: string) {
		if (!hypothesisId || lineageCache[hypothesisId] || lineageLoading[hypothesisId]) return;
		lineageLoading = { ...lineageLoading, [hypothesisId]: true };
		try {
			const res = await fetch(`/api/experiments/lineage/${encodeURIComponent(hypothesisId)}`);
			if (res.ok) {
				const data = await res.json();
				lineageCache = { ...lineageCache, [hypothesisId]: Array.isArray(data) ? data : [] };
			}
		} catch (e) {
			console.warn('Could not fetch hypothesis lineage:', e);
		} finally {
			lineageLoading = { ...lineageLoading, [hypothesisId]: false };
		}
	}

	async function ensureRegimeForRuns(runIds: number[]) {
		const missing = runIds.filter((rid) => {
			if (!rid || regimeLoadingMap[rid]) return false;
			const exp = topExperiments.find((e) => Number(e.run_id) === Number(rid));
			return exp && !exp.regime_summary;
		});
		if (missing.length === 0) return;

		const nextLoading = { ...regimeLoadingMap };
		for (const rid of missing) nextLoading[rid] = true;
		regimeLoadingMap = nextLoading;

		try {
			const res = await fetch('/api/leaderboard/regime-analysis', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ run_ids: missing })
			});
			if (res.ok) {
				const data = await res.json();
				const regimes = data?.regimes || {};
				topExperiments = topExperiments.map((exp) => {
					const rid = Number(exp.run_id);
					const regRes = regimes[String(rid)];
					if (regRes && regRes.regime_summary) {
						return { ...exp, regime_summary: regRes.regime_summary, has_regime_cache: true };
					}
					return exp;
				});
			}
		} catch (e) {
			console.warn('Could not load regime analysis:', e);
		} finally {
			const doneLoading = { ...regimeLoadingMap };
			for (const rid of missing) doneLoading[rid] = false;
			regimeLoadingMap = doneLoading;
		}
	}

	function toggleCompareRun(runId: any) {
		const rid = Number(runId);
		if (!rid || Number.isNaN(rid)) return;
		if (selectedCompareRunIds.includes(rid)) {
			selectedCompareRunIds = selectedCompareRunIds.filter((id) => id !== rid);
		} else {
			selectedCompareRunIds = [...selectedCompareRunIds, rid];
			if (selectedCompareRunIds.length >= 2) {
				isCompareMatrixOpen = true;
				ensureRegimeForRuns(selectedCompareRunIds);
			}
		}
	}

	function getWorstShock(exp: any): { name: string; dd: number } | null {
		const shocks = exp?.shock_results;
		if (!Array.isArray(shocks) || shocks.length === 0) return null;
		let worst = shocks[0];
		for (const s of shocks) {
			if (Number(s?.max_drawdown_pct ?? 0) < Number(worst?.max_drawdown_pct ?? 0)) {
				worst = s;
			}
		}
		return {
			name: String(worst?.shock_name || 'Shock'),
			dd: Number(worst?.max_drawdown_pct ?? 0)
		};
	}

	async function sendLeaderboardChat(promptOverride?: string) {
		const msg = (promptOverride ?? leaderboardChatInput).trim();
		if (!msg || isLeaderboardChatLoading) return;
		if (!promptOverride) leaderboardChatInput = '';
		isLeaderboardChatOpen = true;
		leaderboardChatMessages = [...leaderboardChatMessages, { role: 'user', text: msg }];
		isLeaderboardChatLoading = true;

		try {
			const res = await fetch('/api/leaderboard/chat', {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					message: msg,
					chat_history: leaderboardChatMessages.slice(0, -1).map((m) => ({
						role: m.role,
						content: m.text
					})),
					filters: {
						source: leaderboardSource,
						strategy: leaderboardStrategy,
						best_only: leaderboardBestOnly,
						start_date: leaderboardStartDate || null,
						end_date: leaderboardEndDate || null,
						min_days: leaderboardMinDays,
						sort_by: selectedSort,
						limit: leaderboardLimit
					},
					visible_run_ids: topExperiments.map((e) => Number(e.run_id)).filter((n) => !Number.isNaN(n) && n > 0),
					selected_run_ids: selectedCompareRunIds
				})
			});
			const data = await res.json();
			if (!res.ok) {
				leaderboardChatMessages = [
					...leaderboardChatMessages,
					{ role: 'assistant', text: `⚠️ Fehler: ${data?.detail || res.statusText}` }
				];
			} else {
				leaderboardChatMessages = [
					...leaderboardChatMessages,
					{ role: 'assistant', text: data?.reply || 'Keine Antwort erhalten.', mode: data?.mode }
				];
			}
		} catch (e: any) {
			leaderboardChatMessages = [
				...leaderboardChatMessages,
				{ role: 'assistant', text: `⚠️ Verbindungsfehler: ${e?.message || e}` }
			];
		} finally {
			isLeaderboardChatLoading = false;
			setTimeout(() => {
				if (leaderboardChatScrollArea) {
					leaderboardChatScrollArea.scrollTop = leaderboardChatScrollArea.scrollHeight;
				}
			}, 30);
		}
	}

	function toggleExpandRow(id: any, hypothesisId?: string, runId?: number) {
		const willExpand = expandedExpId !== id;
		expandedExpId = willExpand ? id : null;
		if (willExpand && hypothesisId) {
			fetchHypothesisLineage(hypothesisId);
		}
		if (willExpand && runId) {
			ensureRegimeForRuns([Number(runId)]);
		}
	}

	async function copyConfigJson(exp: any) {
		try {
			const cfg = exp.config || {};
			await navigator.clipboard.writeText(JSON.stringify(cfg, null, 2));
			const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id;
			copiedExpId = expKey;
			setTimeout(() => {
				if (copiedExpId === expKey) {
					copiedExpId = null;
				}
			}, 2000);
		} catch (err) {
			console.warn('Could not copy config JSON:', err);
		}
	}

	const KB_DOMAIN_LABELS: Record<string, string> = {
		'00_strategy_general': 'Allgemein',
		'01_setup_and_legs': 'Setup & Legs',
		'02_entry_and_filters': 'Entry & Filter',
		'03_exit_and_rolling': 'Exit & Rolling',
		'04_sizing_and_risk': 'Sizing & Risiko',
		'05_regime_and_stress': 'Regime & Stress',
		'06_custom_policy': 'Custom Policy',
		'07_multi_factor': 'Multi-Faktor'
	};

	function formatDomainLabel(slug?: string | null): string {
		if (!slug) return '';
		if (KB_DOMAIN_LABELS[slug]) return KB_DOMAIN_LABELS[slug];
		return slug.replace(/^\d+_/, '').replace(/_/g, ' ');
	}

	function formatDateOnly(val?: string | null): string {
		if (!val) return '';
		return String(val).split(/[ T]/)[0];
	}

	function getCoreParamPills(exp: any): { label: string; cls: string; tip?: string }[] {
		const cfg = exp.config || {};
		const pills: { label: string; cls: string; tip?: string }[] = [];

		if (Array.isArray(cfg.sub_strategies) && cfg.sub_strategies.length > 1) {
			const subs = cfg.sub_strategies;
			const fullTip = subs
				.map((s: any) => {
					const allocPct = Math.round(Number(s.allocation_pct ?? 0.5) * 100);
					const actTxt = Array.isArray(s.activation_rules) && s.activation_rules.length > 0 ? ` [${s.activation_rules.join(', ')}]` : '';
					return `${s.name || s.id} (${allocPct}%)${actTxt}`;
				})
				.join(' | ');
			const preview = subs
				.slice(0, 2)
				.map((s: any) => {
					const rawName = String(s.name || s.id || '').trim();
					const shortName = rawName.length > 22 ? `${rawName.slice(0, 21)}…` : rawName;
					return shortName;
				})
				.join(' + ');
			const rest = subs.length > 2 ? ` +${subs.length - 2}` : '';
			pills.push({
				label: `${subs.length} Sub-Strategien: ${preview}${rest}`,
				cls: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
				tip: fullTip
			});
		}

		// 1. Legs / Structure (DTE & Delta / Wings)
		if (cfg.legs && Array.isArray(cfg.legs) && cfg.legs.length > 0) {
			if (cfg.legs.length === 1) {
				const l = cfg.legs[0];
				if (l.option_type === 'UNDERLYING') {
					pills.push({
						label: `${l.action || 'BUY'} Underlying`,
						cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
					});
				} else {
					const dte = l.target_dte ?? 30;
					const delta = l.target_delta ? `${Math.round(Math.abs(l.target_delta) * 100)}Δ` : '';
					const opt = l.option_type === 'P' ? 'Put' : 'Call';
					pills.push({
						label: `${dte} DTE${delta ? ` · ${delta}` : ''} ${opt}`,
						cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
					});
				}
			} else if (cfg.legs.length === 2) {
				const shortLeg = cfg.legs.find((l: any) => l.action === 'SELL') || cfg.legs[0];
				const longLeg = cfg.legs.find((l: any) => l.action === 'BUY') || cfg.legs[1];
				const dte = shortLeg.target_dte ?? cfg.legs[0].target_dte ?? 30;
				const shortDelta = shortLeg.target_delta ? `${Math.round(Math.abs(shortLeg.target_delta) * 100)}Δ` : '';
				let wingText = '';
				if (longLeg?.strike_offset !== undefined && longLeg?.strike_offset !== null) {
					wingText = `${Math.abs(longLeg.strike_offset)}pt Wing`;
				} else if (longLeg?.target_delta) {
					wingText = `${Math.round(Math.abs(longLeg.target_delta) * 100)}Δ`;
				}
				pills.push({
					label: `${dte} DTE${shortDelta ? ` · ${shortDelta}` : ''}${wingText ? ` / ${wingText}` : ''}`,
					cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
				});
			} else {
				const dte = cfg.legs[0].target_dte ?? 30;
				pills.push({
					label: `${dte} DTE · ${cfg.legs.length} Legs`,
					cls: 'bg-sky-500/10 text-sky-300 border-sky-500/30'
				});
			}
		}

		// 2. Exit Rules (TP / SL / DTE Exit)
		const er = cfg.exit_rules || {};
		const exitParts: string[] = [];
		if (er.profit_target_pct !== undefined && er.profit_target_pct !== null) {
			exitParts.push(`TP ${(er.profit_target_pct * 100).toFixed(0)}%`);
		}
		if (er.stop_loss_pct !== undefined && er.stop_loss_pct !== null) {
			exitParts.push(`SL ${(er.stop_loss_pct * 100).toFixed(0)}%`);
		}
		if (er.dte_limit !== undefined && er.dte_limit !== null && er.dte_limit > 0) {
			exitParts.push(`Exit ${er.dte_limit} DTE`);
		}
		if (exitParts.length > 0) {
			pills.push({
				label: exitParts.join(' · '),
				cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30'
			});
		}

		// 3. Roll Rules
		if (cfg.roll_rules && Array.isArray(cfg.roll_rules) && cfg.roll_rules.length > 0) {
			const r = cfg.roll_rules[0];
			const val = r.trigger_value !== undefined && r.trigger_value !== null ? ` ${r.trigger_value}` : '';
			pills.push({
				label: `Roll @ ${r.trigger_event}${val}`,
				cls: 'bg-purple-500/10 text-purple-300 border-purple-500/30'
			});
		}

		// 4. Entry Filters
		const ef = cfg.entry_filters || {};
		const filterParts: string[] = [];
		if (ef.custom_entry_rules && Array.isArray(ef.custom_entry_rules) && ef.custom_entry_rules.length > 0) {
			filterParts.push(ef.custom_entry_rules[0].slice(0, 18));
		}
		if (ef.distance_to_sma_atr_min !== undefined && ef.distance_to_sma_atr_min !== null) {
			filterParts.push(`SMA${ef.sma_period || 50} Trend`);
		}
		if (filterParts.length > 0) {
			pills.push({
				label: filterParts.join(' · '),
				cls: 'bg-amber-500/10 text-amber-300 border-amber-500/30'
			});
		}

		// 5. Entry-Stop / Throttling
		const stopParts: string[] = [];
		if (ef.min_days_between_entries) stopParts.push(`≥${ef.min_days_between_entries}d Abstand`);
		if (ef.max_entries_per_week) stopParts.push(`Max ${ef.max_entries_per_week}/Wo`);
		if (ef.max_entries_per_month) stopParts.push(`Max ${ef.max_entries_per_month}/Mo`);
		if (ef.cooldown_after_exit_days) stopParts.push(`Exit-CD ${ef.cooldown_after_exit_days}d`);
		if (ef.cooldown_after_loss_days) stopParts.push(`Loss-CD ${ef.cooldown_after_loss_days}d`);
		if (ef.min_spot_move_pct_since_last_entry !== undefined && ef.min_spot_move_pct_since_last_entry !== null) {
			stopParts.push(`Spot ≥${ef.min_spot_move_pct_since_last_entry}%`);
		}
		if (ef.require_signal_reset) stopParts.push('Signal-Reset');
		if (stopParts.length > 0) {
			pills.push({
				label: `🛑 ${stopParts.join(' · ')}`,
				cls: 'bg-rose-500/10 text-rose-300 border-rose-500/30'
			});
		}

		return pills;
	}

	async function markRunAsBest(runId: number) {
		try {
			const res = await fetch(`/api/experiments/mark-best/${runId}`, { method: 'POST' });
			if (res.ok) {
				loadTopExperiments();
				if (sweepResults && sweepResults.length > 0) {
					sweepResults = sweepResults.map((r: any) => ({
						...r,
						is_best_in_session: r.run_id === runId
					}));
				}
			}
		} catch (e) {
			console.warn('Could not mark best run:', e);
		}
	}

	function viewInLeaderboard(sourceFilter: 'all' | 'lab' | 'external' | 'studio' = 'lab') {
		leaderboardSource = sourceFilter;
		switchTab('experiments');
	}

	function loadExperimentIntoStudio(exp: any) {
		const cfg = exp.config || {};
		selectedSavedStrategy = '';
		selectedPreset = 'CUSTOM';
		applyConfigObjectToStudio(cfg, { resetMissingAdvanced: true });
		applyLoadedPolicyCode(exp.policy_code || cfg.policy_code);

		agentModifiedFields = {
			'Geladene Strategie': {
				oldValue: 'Vorheriges Setup',
				newValue: exp.hypothesis_text || `Experiment #${exp.hypothesis_id?.substring(0, 8)}`
			}
		};

		switchTab('studio');
	}

	// Historical Data & Parquet Management State
	let dataSymbol = $state('SPX');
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

	// ThetaData Sync State
	let thetadataStartDate = $state('');
	let thetadataEndDate = $state('');
	let thetadataMock = $state(false);
	let thetadataSyncTarget = $state<'all' | 'index' | 'options'>('all');
	let isThetaSyncing = $state(false);
	let thetadataLog = $state<string | null>(null);
	let isExtractingIndex = $state(false);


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

	let isDownloadingIndex = $state(false);
	let downloadIndexMessage = $state<{ type: 'success' | 'error'; text: string } | null>(null);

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


<div class="flex min-h-screen w-full flex-col bg-slate-950 font-sans text-slate-100 antialiased selection:bg-sky-500/30 selection:text-white">
	<!-- Top App Header -->
	<header class="sticky top-0 z-30 flex flex-wrap lg:flex-nowrap min-h-14 lg:h-14 flex-shrink-0 items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/95 backdrop-blur px-3.5 sm:px-5 py-2 lg:py-0">
		<div class="flex items-center gap-2.5 sm:gap-3 min-w-0 order-1">
			<div class="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg bg-sky-500/20 text-sky-400">
				<TrendingUp class="h-5 w-5" />
			</div>
			<div class="min-w-0">
				<div class="flex items-center gap-2">
					<h1 class="text-sm font-bold tracking-tight text-white truncate">Options Backtester & Lab</h1>
					<span class="flex-shrink-0 rounded bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-400 border border-sky-500/20">Studio v2</span>
				</div>
				<p class="hidden sm:block text-[11px] text-slate-400 truncate">
					Polars Vector Engine &bull; {healthStatus?.model ? `${healthStatus.model} Co-Pilot` : 'Gemini Co-Pilot'}
				</p>
			</div>
		</div>

		<!-- Main Workspace Tabs -->
		<nav aria-label="Hauptnavigation" class="order-3 lg:order-2 w-full lg:w-auto flex items-center gap-1 rounded-lg bg-slate-950/70 p-1 border border-slate-800 overflow-x-auto max-w-full">
			<button
				onclick={() => switchTab('studio')}
				class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
				'studio'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
			>
				<Sliders class="h-3.5 w-3.5" />
				Strategy Studio
			</button>
			<button
				onclick={() => switchTab('lab')}
				class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
				'lab'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
			>
				<Sparkles class="h-3.5 w-3.5" />
				Research Lab
				{#if isSweeping}
					<span class="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" title="Forschung läuft im Hintergrund"></span>
				{/if}
			</button>
			<button
				onclick={() => switchTab('experiments')}
				class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
				'experiments'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
			>
				<BarChart3 class="h-3.5 w-3.5" />
				Leaderboard
			</button>
			<button
				onclick={() => switchTab('knowledge')}
				class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
				'knowledge'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
			>
				<Bookmark class="h-3.5 w-3.5" />
				Knowledge Base
			</button>
			<button
				onclick={() => switchTab('data')}
				class="flex flex-shrink-0 items-center gap-1.5 sm:gap-2 rounded-md px-2.5 sm:px-3.5 py-1.5 text-xs font-medium whitespace-nowrap transition {activeTab ===
				'data'
					? 'bg-sky-600 text-white shadow-sm'
					: 'text-slate-400 hover:text-white hover:bg-slate-800/50'}"
			>
				<Database class="h-3.5 w-3.5" />
				Daten & Parquet
			</button>
		</nav>

		<!-- Status & System Indicators -->
		<div class="flex flex-shrink-0 items-center gap-2 sm:gap-3 order-2 lg:order-3">
			{#if healthStatus}
				{#if healthStatus.agent_live}
					<span
						title={`API Online • Model: ${healthStatus.model || 'active'}`}
						class="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-emerald-400 border border-emerald-500/20 whitespace-nowrap"
					>
						<span class="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
						<span><span class="hidden sm:inline">Agent&nbsp;</span>Live</span>
					</span>
				{:else}
					<span
						title={healthStatus.agent_last_error || 'Co-Pilot Agent nicht live (Offline/Fallback)'}
						class="inline-flex items-center gap-1.5 rounded-full bg-amber-500/10 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-amber-300 border border-amber-500/20 whitespace-nowrap"
					>
						<span class="h-1.5 w-1.5 rounded-full bg-amber-400"></span>
						<span><span class="hidden sm:inline">Engine OK &bull;&nbsp;</span>Agent Offline</span>
					</span>
				{/if}
			{:else}
				<span title="Systemstatus wird geladen" class="inline-flex items-center gap-1.5 rounded-full bg-slate-800/80 px-2 sm:px-2.5 py-0.5 sm:py-1 text-[10px] sm:text-[11px] font-medium text-slate-400 border border-slate-700 whitespace-nowrap">
					<span class="h-1.5 w-1.5 rounded-full bg-slate-400 animate-pulse"></span>
					<span>Status...</span>
				</span>
			{/if}
		</div>
	</header>

	<!-- Main App Content -->
	<main class="flex-1 w-full min-h-0 p-3.5">
		{#if activeTab === 'studio'}
			<div class="flex flex-col lg:flex-row w-full gap-4 relative pb-24 lg:pb-0">
				<!-- Left Column: Agent Co-Pilot (Collapsible & Resizable; below editor on mobile) -->
				{#if isChatOpen}
					<div
						id="mobile-copilot-panel"
						style="--chat-w: {chatWidth}px;"
						class="order-2 lg:order-1 scroll-mt-16 flex flex-col rounded-xl border border-slate-800 bg-slate-900/90 p-3.5 shadow-2xl lg:sticky lg:top-20 lg:h-[calc(100vh-6rem)] h-[420px] w-full lg:w-[var(--chat-w)] lg:min-w-[300px] max-w-full flex-shrink-0 transition-[width] relative {isDragging ? 'transition-none select-none' : 'duration-150'}"
					>
						<!-- Agent Header -->
						<div class="mb-2.5 flex flex-shrink-0 items-center justify-between border-b border-slate-800 pb-2.5">

							<div class="flex items-center gap-2">
								<div class="rounded-md bg-sky-500/20 p-1 text-sky-400">
									<Bot class="h-4 w-4" />
								</div>
								<div>
									<h2 class="text-xs font-semibold uppercase tracking-wider text-white">
										Strategy Co-Pilot
									</h2>
									<p class="text-[10px] text-slate-400">{healthStatus?.model || 'Gemini Co-Pilot'} &bull; Bidirektional synchronisiert</p>
								</div>
							</div>
							<div class="flex items-center gap-1">
								<button
									onclick={() => (isChatOpen = false)}
									title="Agent Co-Pilot einklappen"
									class="rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white transition"
								>
									<ChevronLeft class="h-4 w-4" />
								</button>
							</div>
						</div>

						<!-- Agent Messages List -->
						<div bind:this={chatScrollArea} class="flex-1 min-h-0 space-y-3 overflow-y-auto pr-1 text-xs">
							{#each chatMessages as msg}
								<div class="flex flex-col {msg.role === 'user' ? 'items-end' : 'items-start'}">
									<div
										class="max-w-[92%] rounded-xl px-3.5 py-2.5 leading-relaxed shadow-sm {msg.role ===
										'user'
											? 'bg-sky-600 text-white'
											: 'bg-slate-800/90 text-slate-200 border border-slate-700/60'}"
									>
										<div class="prose prose-invert prose-xs whitespace-pre-wrap max-w-none text-xs">
											{msg.text}
										</div>

										<!-- Structured Parameters Notice Card -->
										{#if msg.suggestedConfig && Object.keys(msg.suggestedConfig).length > 0}
											<div class="mt-2.5 rounded-lg border border-sky-500/30 bg-sky-950/40 p-2.5 text-slate-200">
												<div class="flex items-center justify-between text-[11px] font-semibold text-sky-400 mb-1.5 border-b border-sky-500/20 pb-1">
													<span class="flex items-center gap-1.5">
														<Sparkles class="h-3 w-3" />
														Vom Agenten vorgeschlagene Parameter
													</span>
													<span class="text-[10px] text-emerald-400 bg-emerald-500/10 px-1.5 py-0.5 rounded">Aktiv im Editor</span>
												</div>
												<div class="grid grid-cols-2 gap-1.5 text-[10px] font-mono">
													{#each Object.entries(msg.suggestedConfig) as [key, val]}
														<div class="bg-slate-900/60 rounded px-2 py-1 flex items-center justify-between border border-slate-800">
															<span class="text-slate-400">{key}:</span>
															<span class="font-bold text-sky-300">
																{typeof val === 'object' ? JSON.stringify(val).substring(0, 18) : val}
															</span>
														</div>
													{/each}
												</div>
											</div>
										{/if}

										<!-- Synthesized Policy Code Card -->
										{#if msg.code}
											<div class="mt-2.5 rounded-lg bg-slate-950 p-2.5 font-mono text-[11px] text-emerald-400 border border-emerald-500/30">
												<div class="mb-1 flex items-center justify-between text-[10px] text-slate-400 border-b border-slate-800 pb-1">
													<span class="flex items-center gap-1 text-emerald-400 font-semibold">
														<ShieldCheck class="h-3 w-3" />
														Synthetisierte Composable Policy
													</span>
													<button
														onclick={() => {
															policyCode = msg.code || '';
															showPolicyEditor = true;
															validatePolicyCode();
														}}
														class="text-sky-400 hover:underline"
													>
														Im Editor ansehen
													</button>
												</div>
												<pre class="overflow-x-auto max-h-36 py-1">{msg.code}</pre>
											</div>
										{/if}
									</div>
								</div>
							{/each}

							{#if isChatLoading}
								<div class="flex items-center gap-2 rounded-lg bg-slate-800/40 p-2.5 text-xs italic text-slate-400">
									<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
									Agent analysiert Strategie und formuliert Trading-Logik...
								</div>
							{/if}
						</div>

						<!-- Quick Discussion Chips -->
						<div class="my-2 flex flex-shrink-0 flex-wrap gap-1">
							<button
								onclick={() =>
									(chatInput = 'Rolle den Short Put bei 0.30 Delta auf 35 DTE, wenn mindestens 0.20$ Credit entsteht.')}
								class="rounded-full bg-slate-800/80 px-2.5 py-0.5 text-[10px] text-slate-400 hover:bg-slate-700 hover:text-white transition"
							>
								+ Delta Roll bei 0.30
							</button>
							<button
								onclick={() => (chatInput = 'Halbiere das Risiko, wenn der VIX über 25 liegt.')}
								class="rounded-full bg-slate-800/80 px-2.5 py-0.5 text-[10px] text-slate-400 hover:bg-slate-700 hover:text-white transition"
							>
								+ VIX Regime Sizing
							</button>
							<button
								onclick={() => (chatInput = 'Konfiguriere einen 45 DTE Iron Condor mit 0.15 Delta Short Strikes.')}
								class="rounded-full bg-slate-800/80 px-2.5 py-0.5 text-[10px] text-slate-400 hover:bg-slate-700 hover:text-white transition"
							>
								+ Iron Condor 45 DTE
							</button>
						</div>

						<!-- Chat Input Bar -->
						<div class="flex flex-shrink-0 items-center gap-2 pt-2 border-t border-slate-800">
							<input
								type="text"
								bind:value={chatInput}
								onkeydown={(e) => e.key === 'Enter' && sendMessage()}
								placeholder="Diskutiere oder weise Logik an (z.B. 'in Situation XY rollen')..."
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

					<!-- Resizer Handle (Desktop only) -->
					<!-- svelte-ignore a11y_no_static_element_interactions -->
					<div
						onpointerdown={startResizing}
						role="separator"
						aria-orientation="vertical"
						title="Breite anpassen durch Ziehen"
						class="hidden lg:flex lg:order-1 group relative h-full w-3 flex-shrink-0 cursor-col-resize items-center justify-center transition hover:bg-sky-500/10 {isDragging ? 'bg-sky-500/20' : ''}"
					>
						<div class="h-10 w-1 rounded-full bg-slate-700 transition group-hover:bg-sky-400 group-hover:w-1.5 {isDragging ? 'bg-sky-400' : ''}"></div>
					</div>
				{:else}
					<!-- Expand Agent Sidebar Button -->
					<div class="order-2 lg:order-1 flex flex-shrink-0 flex-col justify-start mb-2 lg:mb-0">
						<button
							onclick={() => (isChatOpen = true)}
							title="Agent Co-Pilot einblenden"
							class="flex items-center justify-center sm:justify-start gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-2 text-xs font-semibold text-slate-300 shadow-lg hover:bg-slate-800 hover:text-white transition"
						>
							<Bot class="h-4 w-4 text-sky-400" />
							<span>Agent Co-Pilot einblenden</span>
							<ChevronRight class="h-4 w-4 text-slate-400" />
						</button>
					</div>
				{/if}

				<!-- Right Column: Manual Strategy Studio & Analytics Workbench -->
				<div class="order-1 lg:order-2 flex-1 min-w-0 flex flex-col space-y-4 lg:pb-16">

					<!-- Top Action Bar & Strategy Presets -->
					<div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/90 p-3 shadow-lg">
						<div class="flex flex-wrap items-center gap-2.5 sm:gap-3 w-full sm:w-auto min-w-0">
							<div class="flex flex-wrap items-center gap-2 w-full sm:w-auto min-w-0">
								<span class="text-xs font-semibold text-slate-400">Symbol:</span>
								<select
									aria-label="Basiswert Symbol"
									value={dataSymbol}
									onchange={(e) => onSymbolChange((e.target as HTMLSelectElement).value)}
									class="rounded-lg border border-sky-500/30 bg-slate-950 px-2 py-2 sm:py-1.5 font-mono text-xs font-bold text-sky-300 focus:border-sky-500 focus:outline-none"
								>
									{#each DEFAULT_SYMBOLS as sym}
										<option value={sym.code}>{sym.code}</option>
									{/each}
									{#if !DEFAULT_SYMBOLS.some((s) => s.code === dataSymbol)}
										<option value={dataSymbol}>{dataSymbol}</option>
									{/if}
								</select>
								<span class="text-xs font-semibold text-slate-400">Strategie:</span>
								<select
									value={selectedSavedStrategy ? `SAVED:${selectedSavedStrategy}` : selectedPreset}
									onchange={(e) => {
										const val = (e.target as HTMLSelectElement).value;
										if (val.startsWith('SAVED:')) {
											loadSavedStrategyIntoStudio(val.replace('SAVED:', ''));
										} else {
											selectedSavedStrategy = '';
											applyPreset(val as PresetKey);
										}
									}}
									class="flex-1 sm:flex-initial min-w-[180px] rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 sm:py-1.5 text-xs font-medium text-white focus:border-sky-500 focus:outline-none"
								>
									<optgroup label="Standard-Presets">
										<option value="BULL_PUT_SPREAD">Bull Put Spread (Credit)</option>
										<option value="BEAR_CALL_SPREAD">Bear Call Spread (Credit)</option>
										<option value="IRON_CONDOR">Iron Condor (4 Legs)</option>
										<option value="STRANGLE">Short Strangle (Naked Put & Call)</option>
										<option value="NAKED_PUT">Naked Short Put</option>
										<option value="CUSTOM">Benutzerdefiniert (Custom)</option>
									</optgroup>
									{#if Object.keys(savedStrategies).length > 0}
										<optgroup label="💾 Gespeicherte Strategien">
											{#each Object.keys(savedStrategies) as name}
												<option value={`SAVED:${name}`}>{name}</option>
											{/each}
										</optgroup>
									{/if}
								</select>

								<button
									onclick={() => {
										newStrategyName = selectedSavedStrategy || '';
										isSaveModalOpen = true;
									}}
									title="Aktuelle Strategie speichern"
									class="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition"
								>
									<Bookmark class="h-3.5 w-3.5 text-sky-400" />
									<span>Strategie speichern</span>
								</button>

								{#if selectedSavedStrategy}
									<button
										onclick={() => deleteSavedStrategy(selectedSavedStrategy)}
										title={`Gespeicherte Strategie "${selectedSavedStrategy}" löschen`}
										class="rounded-lg border border-slate-700 bg-slate-800 hover:bg-rose-950 hover:border-rose-700 p-1.5 text-slate-400 hover:text-rose-400 transition"
									>
										<Trash2 class="h-3.5 w-3.5" />
									</button>
								{/if}

								{#if saveFeedbackMessage}
									<span class="rounded bg-emerald-500/20 px-2 py-0.5 text-[11px] font-medium text-emerald-300 border border-emerald-500/30 animate-pulse">
										{saveFeedbackMessage}
									</span>
								{/if}
							</div>

							{#if hasAgentModifications}
								<div class="flex items-center gap-1.5 rounded-full bg-sky-500/10 border border-sky-500/20 px-2.5 py-0.5 text-[11px] text-sky-400">
									<Sparkles class="h-3 w-3" />
									<span>Vom Agenten synchronisiert</span>
									<button
										onclick={clearAgentModifications}
										title="Markierung zurücksetzen"
										class="ml-1 text-slate-400 hover:text-white"
									>
										<X class="h-3 w-3" />
									</button>
								</div>
							{/if}
						</div>

						<div class="flex items-center gap-2 w-full sm:w-auto">
							<button
								onclick={runStudioStressTest}
								disabled={isRunningStressTest || isRunningBacktest}
								title="Testet die aktuelle Konfiguration auf historischen Marktschocks (Volmageddon 2018, COVID-19 2020, Bear Market 2022)"
								class="flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-950/40 px-3 py-2 text-xs font-semibold text-amber-300 shadow-sm hover:bg-amber-600 hover:text-white active:scale-95 disabled:opacity-50 transition"
							>
								{#if isRunningStressTest}
									<RefreshCw class="h-3.5 w-3.5 animate-spin" />
									<span>Stresstest...</span>
								{:else}
									<Flame class="h-3.5 w-3.5" />
									<span>Stresstest</span>
								{/if}
							</button>

							<button
								onclick={runActiveBacktest}
								disabled={isRunningBacktest || isRunningStressTest}
								class="hidden lg:flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-bold text-white shadow-md hover:bg-emerald-500 active:scale-95 disabled:opacity-50 transition whitespace-nowrap"
							>
								{#if isRunningBacktest}
									<RefreshCw class="h-4 w-4 animate-spin" />
									<span>Berechne... ({elapsedSeconds.toFixed(1)}s)</span>
								{:else}
									<Play class="h-4 w-4 fill-white" />
									<span>Backtest Starten</span>
								{/if}
							</button>

							{#if backtestDuration !== null}
								<div class="flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-950/40 px-2.5 py-1.5 text-xs text-emerald-400 font-medium animate-fadeIn">
									<Zap class="h-3.5 w-3.5" />
									<span>{backtestDuration}s</span>
								</div>
							{/if}
						</div>
					</div>

					<!-- Agent Notification Banner if updated -->
					{#if hasAgentModifications}
						<div class="flex items-center justify-between rounded-lg border border-sky-500/30 bg-sky-950/30 px-3.5 py-2 text-xs text-sky-300">
							<div class="flex items-center gap-2">
								<Sparkles class="h-4 w-4 text-sky-400" />
								<span>
									<strong>Parameter aktualisiert:</strong> Der Agent hat Werte angepasst ({Object.keys(agentModifiedFields).join(', ')}). Du kannst sie jederzeit manuell ändern.
								</span>
							</div>
							<button
								onclick={clearAgentModifications}
								class="rounded bg-sky-600/30 px-2 py-0.5 text-[11px] hover:bg-sky-600 hover:text-white transition"
							>
								Verstanden
							</button>
						</div>
					{/if}

					<!-- Section 0: Composite Sub-Strategy Tab Bar & Slot Settings -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3.5 shadow-xl space-y-3">
						<div class="flex flex-wrap items-center justify-between gap-2">
							<div class="flex flex-wrap items-center gap-1.5">
								<span class="text-[11px] font-bold uppercase tracking-wider text-slate-400 mr-1">
									🧩 Strategie-Aufbau:
								</span>
								{#if subStrategies.length === 0}
									<span class="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-950/40 px-2.5 py-1 text-xs font-semibold text-sky-300">
										<span>Einzelstrategie (100% Portfolio)</span>
									</span>
								{:else}
									{#each subStrategies as slot, sIdx}
										<div class="inline-flex items-center rounded-lg border transition {activeSubStrategyIndex === sIdx ? 'border-purple-500 bg-purple-950/50 text-purple-200 shadow-sm' : 'border-slate-700/80 bg-slate-950/70 text-slate-400 hover:text-slate-200'}">
											<button
												type="button"
												onclick={() => selectSubStrategyTab(sIdx)}
												class="flex items-center gap-1.5 px-2.5 py-1 text-xs font-semibold"
											>
												<span class="font-mono text-[10px] opacity-75">#{sIdx + 1}</span>
												<span>{slot.name || `Slot ${sIdx + 1}`}</span>
												<span class="rounded bg-slate-900/80 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
													{Math.round((slot.allocation_pct ?? 0.5) * 100)}%
												</span>
												{#if slot.activation_rules_text && slot.activation_rules_text.trim()}
													{@const regimeLines = slot.activation_rules_text.split('\n').map((l) => l.trim()).filter(Boolean)}
													<span class="rounded bg-amber-500/20 px-1.5 py-0.5 font-mono text-[9px] text-amber-300" title={slot.activation_rules_text}>
														{regimeLines[0]}{regimeLines.length > 1 ? ` (+${regimeLines.length - 1})` : ''}
													</span>
												{/if}
											</button>
											<button
												type="button"
												onclick={() => removeSubStrategySlot(sIdx)}
												title="Sub-Strategie entfernen"
												class="px-1.5 py-1 text-slate-500 hover:text-rose-400 transition border-l border-slate-800"
											>
												&times;
											</button>
										</div>
									{/each}
								{/if}
							</div>

							<div class="flex flex-wrap items-center gap-1.5">
								{#if subStrategies.length > 1}
									<button
										type="button"
										onclick={equalizeSubStrategyAllocations}
										title="Kapital-Allokation gleichmäßig auf alle Sub-Strategien verteilen"
										class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition"
									>
										Gleichgewichten
									</button>
								{/if}
								<button
									type="button"
									onclick={() => addSubStrategyFromSource('CURRENT')}
									class="flex items-center gap-1 rounded-lg bg-purple-600/30 border border-purple-500/40 px-2.5 py-1 text-[11px] font-semibold text-purple-200 hover:bg-purple-600 hover:text-white transition"
								>
									<Plus class="h-3.5 w-3.5" />
									<span>Sub-Strategie</span>
								</button>
								<select
									bind:value={addSubStrategySelectValue}
									onchange={(e) => {
										const val = e.currentTarget.value;
										if (val) addSubStrategyFromSource(val);
									}}
									class="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-300 focus:border-purple-500 focus:outline-none max-w-[230px]"
								>
									<option value="">+ Aus Vorlage / Leaderboard...</option>
									<option value="CURRENT">Aktuelle Editor-Strategie duplizieren</option>
									<optgroup label="Standard-Presets">
										<option value="PRESET:BULL_PUT_SPREAD">Bull Put Credit Spread</option>
										<option value="PRESET:BEAR_CALL_SPREAD">Bear Call Credit Spread</option>
										<option value="PRESET:IRON_CONDOR">Iron Condor</option>
										<option value="PRESET:STRANGLE">Short Strangle</option>
										<option value="PRESET:NAKED_PUT">Short Naked Put</option>
										<option value="PRESET:LONG_PUT_HEDGE">Long Put Tail-Hedge</option>
									</optgroup>
									{#if Object.keys(savedStrategies).length > 0}
										<optgroup label="Gespeicherte Strategien">
											{#each Object.keys(savedStrategies) as sName}
												<option value={`SAVED:${sName}`}>{sName}</option>
											{/each}
										</optgroup>
									{/if}
									{#if topExperiments.length > 0}
										<optgroup label="Top Leaderboard Runs">
											{#each topExperiments.slice(0, 15) as exp}
												{@const expId = exp.run_id ?? exp.id ?? exp.hypothesis_id}
												<option value={`EXP:${expId}`}>
													[{exp.strategy_label || exp.strategy_type || 'Run'}] SR {exp.sharpe_ratio?.toFixed(2)} — {(exp.hypothesis_text || '').slice(0, 38)}
												</option>
											{/each}
										</optgroup>
									{/if}
								</select>
							</div>
						</div>

						{#if subStrategies.length > 0 && subStrategies[activeSubStrategyIndex]}
							{@const activeSlot = subStrategies[activeSubStrategyIndex]}
							{@const totalAllocPct = Math.round(subStrategies.reduce((acc, s) => acc + Number(s.allocation_pct ?? 0), 0) * 100)}
							<div class="rounded-lg border border-purple-500/30 bg-slate-950/80 p-3 space-y-3 text-xs">
								<div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2">
									<div class="flex items-center gap-2">
										<span class="rounded bg-purple-500/20 border border-purple-500/40 px-2 py-0.5 font-mono text-[10px] font-bold text-purple-300">
											Aktiver Slot #{activeSubStrategyIndex + 1}
										</span>
										<span class="text-[11px] text-slate-400">
											Alle Regler unten (Legs, Entry, Exit, Rolling, Sizing) bearbeiten direkt diesen Slot.
										</span>
									</div>
									<div class="flex items-center gap-1.5">
										<span class="text-[11px] text-slate-400">Vorlage in Slot laden:</span>
										<select
											value=""
											onchange={(e) => {
												const v = e.currentTarget.value;
												if (v) {
													applyTemplateToActiveSlot(v);
													e.currentTarget.value = '';
												}
											}}
											class="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-200 max-w-[200px]"
										>
											<option value="">Vorlage wählen...</option>
											<optgroup label="Standard-Presets">
												<option value="PRESET:BULL_PUT_SPREAD">Bull Put Credit Spread</option>
												<option value="PRESET:BEAR_CALL_SPREAD">Bear Call Credit Spread</option>
												<option value="PRESET:IRON_CONDOR">Iron Condor</option>
												<option value="PRESET:STRANGLE">Short Strangle</option>
												<option value="PRESET:NAKED_PUT">Short Naked Put</option>
												<option value="PRESET:LONG_PUT_HEDGE">Long Put Tail-Hedge</option>
											</optgroup>
											{#if Object.keys(savedStrategies).length > 0}
												<optgroup label="Gespeicherte Strategien">
													{#each Object.keys(savedStrategies) as sName}
														<option value={`SAVED:${sName}`}>{sName}</option>
													{/each}
												</optgroup>
											{/if}
											{#if topExperiments.length > 0}
												<optgroup label="Top Leaderboard Runs">
													{#each topExperiments.slice(0, 15) as exp}
														{@const expId = exp.run_id ?? exp.id ?? exp.hypothesis_id}
														<option value={`EXP:${expId}`}>
															SR {exp.sharpe_ratio?.toFixed(2)} — {(exp.hypothesis_text || '').slice(0, 35)}
														</option>
													{/each}
												</optgroup>
											{/if}
										</select>
									</div>
								</div>

								<!-- Zeile 1: Name, Allokation, Max Sub-Margin -->
								<div class="grid grid-cols-1 sm:grid-cols-12 gap-3 items-start">
									<div class="sm:col-span-5">
										<label class="block text-[10px] font-bold uppercase text-slate-400 mb-1" for="sub-slot-name">
											Slot-Name
										</label>
										<input
											id="sub-slot-name"
											type="text"
											bind:value={subStrategies[activeSubStrategyIndex].name}
											placeholder="z.B. Core PCS"
											class="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-purple-500 focus:outline-none"
										/>
									</div>

									<div class="sm:col-span-3">
										<div class="flex items-center justify-between mb-1">
											<label class="block text-[10px] font-bold uppercase text-slate-400" for="sub-slot-alloc">
												Kapital-Allokation (%)
											</label>
											<span class="font-mono text-[10px] font-semibold {totalAllocPct === 100 ? 'text-emerald-400' : 'text-amber-400'}">
												Summe: {totalAllocPct}%
											</span>
										</div>
										<div class="relative">
											<input
												id="sub-slot-alloc"
												type="text"
												inputmode="decimal"
												value={slotAllocInput}
												oninput={(e) => handleSlotAllocInput(e.currentTarget.value)}
												onblur={commitSlotAllocInput}
												placeholder="z.B. 50"
												class="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 pr-7 text-xs font-mono text-emerald-400 focus:border-purple-500 focus:outline-none"
											/>
											<span class="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[11px] font-mono text-slate-500">%</span>
										</div>
									</div>

									<div class="sm:col-span-4">
										<label class="block text-[10px] font-bold uppercase text-slate-400 mb-1" for="sub-slot-margin">
											Max Sub-Margin (%)
										</label>
										<div class="relative">
											<input
												id="sub-slot-margin"
												type="text"
												inputmode="decimal"
												placeholder="Auto (Global-Limit)"
												value={slotMarginInput}
												oninput={(e) => handleSlotMarginInput(e.currentTarget.value)}
												onblur={commitSlotMarginInput}
												class="w-full rounded border border-slate-700 bg-slate-900 px-2.5 py-1.5 pr-7 text-xs font-mono text-slate-200 placeholder-slate-500 focus:border-purple-500 focus:outline-none"
											/>
											<span class="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[11px] font-mono text-slate-500">%</span>
										</div>
									</div>
								</div>

								<!-- Zeile 2: Regime-Aktivierungsregeln (volle Breite, mehrzeilig) -->
								<div class="space-y-1.5 pt-1 border-t border-slate-800/70">
									<div class="flex flex-wrap items-center justify-between gap-2">
										<label class="block text-[10px] font-bold uppercase text-slate-400" for="sub-slot-regime">
											Regime-Aktivierungsregeln (1 Regel pro Zeile, leer = immer aktiv)
										</label>
										<div class="flex flex-wrap items-center gap-1">
											<span class="text-[10px] text-slate-500">Schnell einfügen:</span>
											{#each ['vix < 25', 'vix >= 25', 'vix_ratio < 1.0', 'close > sma(200)', 'close < sma(200)'] as quickRule}
												<button
													type="button"
													onclick={() => appendRegimeRule(quickRule)}
													class="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300 hover:bg-slate-700 transition"
												>
													+ {quickRule}
												</button>
											{/each}
										</div>
									</div>
									<textarea
										id="sub-slot-regime"
										rows="3"
										bind:value={subStrategies[activeSubStrategyIndex].activation_rules_text}
										placeholder="z.B.&#10;vix < 25&#10;close > sma(200)"
										class="w-full min-h-[68px] resize-y rounded border border-slate-700 bg-slate-900 p-2 text-xs font-mono text-amber-300 placeholder-slate-600 focus:border-purple-500 focus:outline-none"
									></textarea>
									<label class="flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer select-none">
										<input
											type="checkbox"
											bind:checked={subStrategies[activeSubStrategyIndex].force_exit_on_deactivate}
											class="h-3.5 w-3.5 rounded border-slate-700 bg-slate-900 text-purple-600"
										/>
										<span>Bei Regime-Wechsel offene Trades dieses Slots sofort schließen (Force Exit statt Run-Off)</span>
									</label>
								</div>
							</div>
						{/if}
					</div>

					<!-- Section 1: Multi-Leg Options Builder -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
						<div class="mb-3 flex items-center justify-between border-b border-slate-800 pb-2">
							<div class="flex items-center gap-2">
								<Layers class="h-4 w-4 text-sky-400" />
								<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
									Option Legs & Strike Selection ({legs.length} Legs)
								</h3>
							</div>
							<button
								onclick={addLeg}
								disabled={legs.length >= 4 || isUnderlyingStrategy}
								class="flex items-center gap-1 rounded bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition disabled:opacity-40"
							>
								<Plus class="h-3.5 w-3.5" />
								Leg Hinzufügen
							</button>
						</div>

						<div class="space-y-2.5">
							{#each legs as leg, idx}
								<div class="flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs">
									<span class="rounded bg-slate-800 px-2 py-1 font-mono text-[10px] font-bold text-slate-400">
										#{idx + 1}
									</span>

									<!-- Action BUY/SELL -->
									<div class="flex items-center rounded-md border border-slate-700 bg-slate-900 p-0.5">
										<button
											type="button"
											onclick={() => {
												leg.action = 'SELL';
												selectedPreset = 'CUSTOM';
											}}
											class="rounded px-2.5 py-1 text-[11px] font-bold transition {leg.action === 'SELL'
												? 'bg-amber-600 text-white'
												: 'text-slate-400 hover:text-white'}"
										>
											SELL
										</button>
										<button
											type="button"
											onclick={() => {
												leg.action = 'BUY';
												selectedPreset = 'CUSTOM';
											}}
											class="rounded px-2.5 py-1 text-[11px] font-bold transition {leg.action === 'BUY'
												? 'bg-emerald-600 text-white'
												: 'text-slate-400 hover:text-white'}"
										>
											BUY
										</button>
									</div>

									<!-- Option Type PUT/CALL/UNDERLYING -->
									<div class="flex items-center rounded-md border border-slate-700 bg-slate-900 p-0.5">
										<button
											type="button"
											onclick={() => {
												leg.option_type = 'P';
												if (leg.target_dte === null || leg.target_dte === undefined) leg.target_dte = 30;
												if (idx === 0 && (leg.target_delta === undefined || leg.target_delta === null)) leg.target_delta = 0.20;
												selectedPreset = 'CUSTOM';
											}}
											class="rounded px-2.5 py-1 text-[11px] font-bold transition {leg.option_type === 'P'
												? 'bg-sky-600 text-white'
												: 'text-slate-400 hover:text-white'}"
										>
											PUT (P)
										</button>
										<button
											type="button"
											onclick={() => {
												leg.option_type = 'C';
												if (leg.target_dte === null || leg.target_dte === undefined) leg.target_dte = 30;
												if (idx === 0 && (leg.target_delta === undefined || leg.target_delta === null)) leg.target_delta = 0.20;
												selectedPreset = 'CUSTOM';
											}}
											class="rounded px-2.5 py-1 text-[11px] font-bold transition {leg.option_type === 'C'
												? 'bg-indigo-600 text-white'
												: 'text-slate-400 hover:text-white'}"
										>
											CALL (C)
										</button>
										{#if idx === 0}
											<button
												type="button"
												onclick={() => switchToUnderlyingMode(leg.action)}
												class="rounded px-2.5 py-1 text-[11px] font-bold transition {leg.option_type === 'UNDERLYING'
													? 'bg-emerald-600 text-white'
													: 'text-slate-400 hover:text-white'}"
											>
												UNDERLYING
											</button>
										{/if}
									</div>

									{#if leg.option_type !== 'UNDERLYING'}
										{#if idx === 0}
										<!-- Target Delta for Anchor Leg -->
										<div class="flex items-center gap-1.5">
											<span class="text-[10px] font-medium text-slate-400">Target Delta:</span>
											<input
												type="number"
												min="0.01"
												max="0.95"
												step="0.01"
												bind:value={leg.target_delta}
												class="w-20 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-center font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
											/>
										</div>
									{:else}
										<!-- Mode Switcher & Input for Wings / Spreads -->
										<div class="flex items-center gap-1.5">
											<div class="flex items-center rounded border border-slate-700 bg-slate-900 p-0.5">
												<button
													type="button"
													onclick={() => {
														leg.mode = 'DELTA';
														if (leg.target_delta === undefined || leg.target_delta === null) leg.target_delta = 0.10;
														selectedPreset = 'CUSTOM';
													}}
													class="rounded px-1.5 py-0.5 text-[10px] font-bold transition {(leg.mode ?? 'DELTA') === 'DELTA'
														? 'bg-sky-600 text-white'
														: 'text-slate-400 hover:text-white'}"
												>
													Delta
												</button>
												<button
													type="button"
													onclick={() => {
														leg.mode = 'OFFSET';
														if (leg.strike_offset === undefined || leg.strike_offset === null) {
															leg.strike_offset = leg.option_type === 'C' ? 25 : -25;
														}
														selectedPreset = 'CUSTOM';
													}}
													class="rounded px-1.5 py-0.5 text-[10px] font-bold transition {leg.mode === 'OFFSET'
														? 'bg-amber-600 text-white'
														: 'text-slate-400 hover:text-white'}"
												>
													Offset Pkt
												</button>
											</div>

											{#if (leg.mode ?? 'DELTA') === 'DELTA'}
												<input
													type="number"
													min="0.01"
													max="0.95"
													step="0.01"
													bind:value={leg.target_delta}
													title="Target Delta"
													class="w-16 rounded border border-slate-700 bg-slate-900 px-1.5 py-1 text-center font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											{:else}
												<input
													type="number"
													step="5"
													bind:value={leg.strike_offset}
													title="Strike Offset in Indexpunkten relativ zum vorherigen Leg (z.B. -25 für Put-Spread oder +25 für Call-Spread)"
													class="w-16 rounded border border-amber-600/60 bg-amber-950/40 px-1.5 py-1 text-center font-mono text-xs text-amber-200 font-bold focus:border-amber-400 focus:outline-none"
												/>
											{/if}
										</div>
									{/if}

									<!-- Target DTE -->
									<div class="flex items-center gap-1.5">
										<span class="text-[10px] font-medium text-slate-400">Target DTE:</span>
										<input
											type="number"
											min="0"
											max="1095"
											bind:value={leg.target_dte}
											class="w-16 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-center font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
										/>
									</div>
									{/if}

									<!-- Contracts / Ratio -->
									<div class="flex items-center gap-1.5">
										<span class="text-[10px] font-medium text-slate-400">{leg.option_type === 'UNDERLYING' ? 'Shares (Ratio):' : 'Ratio:'}</span>
										<input
											type="number"
											min="1"
											max="10"
											bind:value={leg.contracts}
											class="w-14 rounded border border-slate-700 bg-slate-900 px-2 py-1 text-center font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
										/>
									</div>

									<!-- Delete Button -->
									{#if legs.length > 1}
										<button
											onclick={() => removeLeg(idx)}
											title="Leg entfernen"
											class="ml-auto rounded p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-400 transition"
										>
											<Trash2 class="h-4 w-4" />
										</button>
									{/if}
								</div>
							{/each}
						</div>
					</div>

					<!-- Section 2: Horizon, Capital & Risk Management -->
					<div class="grid grid-cols-1 md:grid-cols-2 gap-3.5">
						<!-- Time Horizon & Portfolio Capital -->
						<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
							<h3 class="mb-3 text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
								<Calendar class="h-4 w-4 text-sky-400" />
								Zeitraum & Startkapital
							</h3>

							<div class="grid grid-cols-2 gap-3 text-xs">
								<div>
									<label for="studio-start-date" class="block text-[10px] font-medium text-slate-400">Startdatum</label>
									<input
										id="studio-start-date"
										type="date"
										bind:value={startDate}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div>
									<label for="studio-end-date" class="block text-[10px] font-medium text-slate-400">Enddatum</label>
									<input
										id="studio-end-date"
										type="date"
										bind:value={endDate}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									/>
								</div>
							</div>

							<!-- Quick Date Preset Buttons -->
							<div class="mt-2.5 flex flex-wrap gap-1.5">
								<button
									onclick={() => {
										startDate = '2023-01-01';
										endDate = '2023-12-31';
									}}
									class="rounded bg-slate-800 px-2.5 py-1 sm:px-2 sm:py-0.5 text-[10px] text-slate-400 hover:text-white"
								>
									2023 (1J)
								</button>
								<button
									onclick={() => {
										startDate = '2022-01-01';
										endDate = '2022-12-31';
									}}
									class="rounded bg-slate-800 px-2.5 py-1 sm:px-2 sm:py-0.5 text-[10px] text-slate-400 hover:text-white"
								>
									2022 Bear Market
								</button>
								<button
									onclick={() => {
										startDate = '2020-01-01';
										endDate = '2023-12-31';
									}}
									class="rounded bg-slate-800 px-2.5 py-1 sm:px-2 sm:py-0.5 text-[10px] text-slate-400 hover:text-white"
								>
									2020-2023 (4J)
								</button>
							</div>

							<div class="grid grid-cols-2 gap-3 mt-3 text-xs border-t border-slate-800/80 pt-3">
								<div>
									<label for="studio-initial-capital" class="block text-[10px] font-medium text-slate-400">Startkapital ($)</label>
									<input
										id="studio-initial-capital"
										type="number"
										step="10000"
										bind:value={initialCapital}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									/>
								</div>
								<div>
									<label for="studio-slippage" class="block text-[10px] font-medium text-slate-400">Slippage ($/Leg)</label>
									<input
										id="studio-slippage"
										type="number"
										step="0.01"
										bind:value={slippage}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									/>
								</div>
							</div>
						</div>

						<!-- Position Sizing & Entry/Exit Rules -->
						<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
							<h3 class="mb-3 text-xs font-bold uppercase tracking-wider text-slate-200 flex items-center gap-1.5">
								<DollarSign class="h-4 w-4 text-emerald-400" />
								Sizing, Margin & Entry / Exit Filter
							</h3>

							<!-- Row 1: Position Sizing (Per Trade) -->
							<div class="grid grid-cols-2 gap-3 text-xs">
								<div>
									<span class="block text-[10px] font-medium text-slate-400">Position Sizing (Pro Trade)</span>
									<select
										bind:value={sizingMode}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									>
										<option value="RISK_PCT">Risk % vom Portfolio</option>
										<option value="STATIC">Feste Kontraktanzahl</option>
									</select>
								</div>
								<div>
									{#if sizingMode === 'RISK_PCT'}
										<span class="block text-[10px] font-medium text-slate-400">Risiko % pro Trade (Equity Budget)</span>
										<input
											type="number"
											step="0.005"
											min="0.001"
											max="1.0"
											bind:value={riskPct}
											class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
										/>
										<span class="text-[9px] text-slate-500 block mt-0.5">{(riskPct * 100).toFixed(1)}% der Equity pro Trade</span>
									{:else}
										<span class="block text-[10px] font-medium text-slate-400">Basis-Kontrakte (alle Legs)</span>
										<input
											type="number"
											min="1"
											bind:value={fixedContracts}
											oninput={() => {
												const n = Math.max(1, Number(fixedContracts) || 1);
												legs = legs.map((l) => ({ ...l, contracts: n }));
											}}
											class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
										/>
										<span class="text-[9px] text-slate-500 block mt-0.5">Setzt alle Leg-Ratios auf {fixedContracts}; Ratios pro Leg bleiben sonst erhalten</span>
									{/if}
								</div>
							</div>

							<!-- Row 2: Portfolio Margin Model & Max Utilization Guardrail -->
							<div class="grid grid-cols-2 gap-3 mt-3 text-xs border-t border-slate-800/80 pt-3">
								<div>
									<span class="block text-[10px] font-medium text-slate-400">Margin Modell</span>
									<select
										bind:value={marginMode}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									>
										<option value="REG_T">Reg-T (Standard Margin)</option>
										<option value="CASH_SECURED">Cash-Secured (100% Cash)</option>
									</select>
								</div>
								<div>
									<span class="block text-[10px] font-medium text-slate-400">Max Portfolio Margin (%)</span>
									<input
										type="number"
										step="0.05"
										min="0.10"
										max="2.00"
										bind:value={maxMarginUsagePct}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
									/>
									<span class="text-[9px] text-slate-500 block mt-0.5">Max {(maxMarginUsagePct * 100).toFixed(0)}% Margin über alle Positionen</span>
								</div>
							</div>

							<!-- Row 3: Cash & Interest Toggle -->
							<div class="mt-2.5 flex items-center gap-2">
								<input
									type="checkbox"
									id="earnInterestChk"
									bind:checked={earnInterest}
									class="rounded border-slate-700 bg-slate-950 text-sky-600 focus:ring-sky-500"
								/>
								<label for="earnInterestChk" class="text-[11px] text-slate-300 cursor-pointer">
									Cash-Verzinsung aktiv (Risk-Free Rate auf freies Kapital)
								</label>
							</div>

							<!-- Weekdays Selection -->
							<div class="mt-3">
								<span class="block text-[10px] font-medium text-slate-400 mb-1">Einstiegstage (Weekdays):</span>
								<div class="flex flex-wrap items-center gap-1.5">
									{#each weekdayLabels as day}
										<button
											type="button"
											onclick={() => toggleWeekday(day.id)}
											class="h-9 w-10 sm:h-7 sm:w-9 rounded text-xs font-bold transition {weekdays.includes(day.id)
												? 'bg-sky-600 text-white shadow-sm'
												: 'bg-slate-950 text-slate-400 hover:text-white border border-slate-800'}"
										>
											{day.label}
										</button>
									{/each}
								</div>
							</div>

							<!-- Exit Rules: Profit Target & Stop Loss -->
							<div class="grid {isUnderlyingStrategy ? 'grid-cols-2' : 'grid-cols-3'} gap-2 mt-3 border-t border-slate-800/80 pt-3 text-xs">
								<div>
									<label for="studio-profit-target" class="block text-[10px] font-medium text-slate-400">Profit Target</label>
									<input
										id="studio-profit-target"
										type="number"
										step="0.05"
										min="0"
										placeholder="Aus"
										bind:value={profitTargetPct}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 sm:py-1 text-center font-mono text-xs text-white placeholder-slate-500"
									/>
									<span class="text-[9px] text-slate-500 text-center block mt-0.5">{profitTargetPct !== null && profitTargetPct !== undefined ? `${(profitTargetPct * 100).toFixed(0)}%` : 'Aus'}</span>
								</div>
								<div>
									<label for="studio-stop-loss" class="block text-[10px] font-medium text-slate-400">Stop Loss</label>
									<input
										id="studio-stop-loss"
										type="number"
										step="0.25"
										min="0"
										placeholder="Aus"
										bind:value={stopLossPct}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 sm:py-1 text-center font-mono text-xs text-white placeholder-slate-500"
									/>
									<span class="text-[9px] text-slate-500 text-center block mt-0.5">{stopLossPct !== null && stopLossPct !== undefined ? `${(stopLossPct * 100).toFixed(0)}%` : 'Aus'}</span>
								</div>
								{#if !isUnderlyingStrategy}
								<div>
									<label for="studio-dte-exit" class="block text-[10px] font-medium text-slate-400">DTE Exit</label>
									<input
										id="studio-dte-exit"
										type="number"
										min="0"
										max="365"
										placeholder="Aus"
										bind:value={dteLimit}
										class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 sm:py-1 text-center font-mono text-xs text-white placeholder-slate-500"
									/>
									<span class="text-[9px] text-slate-500 text-center block mt-0.5">{dteLimit !== null && dteLimit !== undefined ? `≤ ${dteLimit} DTE` : 'Bis Verfall'}</span>
								</div>
								{/if}
							</div>

							<!-- Custom Rules (Simple indicator expressions for Entry & Exit) -->
							<div class="mt-3 border-t border-slate-800/80 pt-3">
								<div class="flex flex-wrap items-center justify-between gap-2 mb-1.5">
									<div class="flex items-center gap-1.5">
										<Sliders class="h-3.5 w-3.5 text-sky-400" />
										<span class="text-[10px] font-bold uppercase tracking-wider text-slate-300">
											Benutzerdefinierte Regeln (Custom Rules)
										</span>
										{#if activeCustomRulesCount > 0}
											<span class="rounded bg-sky-500/20 border border-sky-500/30 px-1.5 py-0.5 text-[9px] font-bold text-sky-300">
												{activeCustomRulesCount} aktiv
											</span>
										{/if}
									</div>
									<button
										type="button"
										onclick={() => (showCheatSheet = !showCheatSheet)}
										class="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] font-medium text-sky-400 hover:bg-slate-700 hover:text-white transition flex items-center gap-1"
									>
										<span>💡 Cheat Sheet</span>
										<span>{showCheatSheet ? '▲' : '▼'}</span>
									</button>
								</div>

								{#if showCheatSheet}
									<div class="mb-3 rounded-lg border border-slate-700/80 bg-slate-950 p-2.5 text-[11px] text-slate-300 space-y-2">
										<div class="font-bold text-sky-400 text-[10px] uppercase tracking-wider">
											Verfügbare Variablen & Indikatoren
										</div>
										<div class="grid grid-cols-2 gap-x-3 gap-y-1 text-[10px]">
											<div><code class="text-amber-300">price</code> / <code class="text-amber-300">close</code>: Schlusskurs Basiswert</div>
											<div><code class="text-amber-300">vix</code> / <code class="text-amber-300">vix3m</code>: CBOE VIX &amp; 3M-VIX</div>
											<div><code class="text-emerald-300">sma(N)</code>: SMA über N Tage (z.B. <code class="text-emerald-300">sma(200)</code>)</div>
											<div><code class="text-emerald-300">vix_ratio</code>: VIX / VIX3M (&lt;1 Contango, &gt;1 Backwardation)</div>
											<div><code class="text-emerald-300">ema(N)</code>: EMA über N Tage (z.B. <code class="text-emerald-300">ema(21)</code>)</div>
											<div><code class="text-emerald-300">vix_rank</code> / <code class="text-emerald-300">iv_rank</code>: VIX 252d-Rang (0.0-1.0)</div>
											<div><code class="text-emerald-300">atr(N)</code>: ATR über N Tage (z.B. <code class="text-emerald-300">atr(14)</code>)</div>
											<div><code class="text-sky-300">delta</code> / <code class="text-rose-300">loss_pct</code>: Short-Delta &amp; Verlust % (Exits)</div>
										</div>
										<div class="pt-1.5 border-t border-slate-800/80 flex flex-wrap gap-1">
											<span class="text-[9px] text-slate-400 mr-1 self-center">Schnell einfügen:</span>
											<button
												type="button"
												onclick={() => {
													const rule = '(price - sma(200)) / atr(14) < 13';
													if (!customEntryRulesText.includes(rule)) {
														customEntryRulesText = customEntryRulesText ? `${customEntryRulesText}\n${rule}` : rule;
													}
												}}
												class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-sky-300 hover:bg-slate-700"
											>
												+ (Price - SMA200) / ATR14 &lt; 13
											</button>
											<button
												type="button"
												onclick={() => {
													const rule = 'vix < 25';
													if (!customEntryRulesText.includes(rule)) {
														customEntryRulesText = customEntryRulesText ? `${customEntryRulesText}\n${rule}` : rule;
													}
												}}
												class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-sky-300 hover:bg-slate-700"
											>
												+ VIX &lt; 25
											</button>
											<button
												type="button"
												onclick={() => {
													const rule = 'vix_ratio < 1.0';
													if (!customEntryRulesText.includes(rule)) {
														customEntryRulesText = customEntryRulesText ? `${customEntryRulesText}\n${rule}` : rule;
													}
												}}
												class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-sky-300 hover:bg-slate-700"
											>
												+ VIX/VIX3M &lt; 1.0
											</button>
											<button
												type="button"
												onclick={() => {
													const rule = 'delta >= 0.30 and loss_pct > 20';
													if (!customExitRulesText.includes(rule)) {
														customExitRulesText = customExitRulesText ? `${customExitRulesText}\n${rule}` : rule;
													}
												}}
												class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-amber-300 hover:bg-slate-700"
											>
												+ Delta &ge; 0.30 & Loss &gt; 20%
											</button>
										</div>
									</div>
								{/if}

								<div class="grid grid-cols-2 gap-2 text-xs">
									<div>
										<span class="block text-[10px] font-medium text-slate-400 mb-0.5">
											Einstiegs-Filter (1 Regel pro Zeile)
										</span>
										<textarea
											rows="2"
											bind:value={customEntryRulesText}
											placeholder="z.B.&#10;(price - sma(200)) / atr(14) < 13&#10;vix < 25&#10;close > sma(50)"
											class="w-full rounded border border-slate-700 bg-slate-950 p-1.5 font-mono text-[10px] text-sky-300 placeholder-slate-600 focus:border-sky-500 focus:outline-none"
										></textarea>
									</div>
									<div>
										<span class="block text-[10px] font-medium text-slate-400 mb-0.5">
											Ausstiegs-Filter (1 Regel pro Zeile)
										</span>
										<textarea
											rows="2"
											bind:value={customExitRulesText}
											placeholder="z.B.&#10;delta >= 0.30 and loss_pct > 20&#10;close < ema(21)&#10;pnl >= 100"
											class="w-full rounded border border-slate-700 bg-slate-950 p-1.5 font-mono text-[10px] text-amber-300 placeholder-slate-600 focus:border-sky-500 focus:outline-none"
										></textarea>
									</div>
								</div>
							</div>

							<!-- Advanced Entry Filters & Engine Metrics -->
							<div class="mt-3 border-t border-slate-800/80 pt-2.5">
								<button
									type="button"
									onclick={() => (showAdvancedConfig = !showAdvancedConfig)}
									class="w-full flex items-center justify-between text-[11px] font-semibold text-slate-300 hover:text-white transition"
								>
									<span class="flex items-center gap-1.5">
										<Sliders class="h-3.5 w-3.5 text-violet-400" />
										Erweiterte Filter & Metrik-Optionen
									</span>
									<span class="text-[10px] text-slate-400">{showAdvancedConfig ? '▲ Ausblenden' : '▼ Einblenden'}</span>
								</button>

								{#if showAdvancedConfig}
									<div class="mt-2.5 space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs">
										<div class="grid grid-cols-2 sm:grid-cols-3 gap-2">
											<div>
												<label for="adv-min-price" class="block text-[10px] font-medium text-slate-400">Min Underlying Preis ($)</label>
												<input
													id="adv-min-price"
													type="number"
													step="1"
													min="0"
													placeholder="Keine"
													bind:value={minUnderlyingPrice}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
												/>
											</div>
											{#if !isUnderlyingStrategy}
											<div>
												<label for="adv-min-premium" class="block text-[10px] font-medium text-slate-400">Min Entry Prämie ($)</label>
												<input
													id="adv-min-premium"
													type="number"
													step="0.05"
													min="0"
													placeholder="Keine"
													bind:value={minEntryPremium}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
												/>
											</div>
											{/if}
											<div>
												<label for="adv-sharpe-freq" class="block text-[10px] font-medium text-slate-400">Sharpe Frequenz</label>
												<select
													id="adv-sharpe-freq"
													bind:value={sharpeFrequency}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-white"
												>
													<option value="DAILY">DAILY (252)</option>
													<option value="WEEKLY">WEEKLY (52)</option>
													<option value="MONTHLY">MONTHLY (12)</option>
												</select>
											</div>
										</div>

										<div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
											<div>
												<label for="adv-sma-period" class="block text-[10px] font-medium text-slate-400">SMA Period</label>
												<input
													id="adv-sma-period"
													type="number"
													min="2"
													max="500"
													bind:value={smaPeriod}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white"
												/>
											</div>
											<div>
												<label for="adv-atr-period" class="block text-[10px] font-medium text-slate-400">ATR Period</label>
												<input
													id="adv-atr-period"
													type="number"
													min="2"
													max="200"
													bind:value={atrPeriod}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white"
												/>
											</div>
											<div>
												<label for="adv-sma-atr-min" class="block text-[10px] font-medium text-slate-400">SMA-ATR Dist Min</label>
												<input
													id="adv-sma-atr-min"
													type="number"
													step="0.5"
													placeholder="Aus"
													bind:value={distanceToSmaAtrMin}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
												/>
											</div>
											<div>
												<label for="adv-sma-atr-max" class="block text-[10px] font-medium text-slate-400">SMA-ATR Dist Max</label>
												<input
													id="adv-sma-atr-max"
													type="number"
													step="0.5"
													placeholder="Aus"
													bind:value={distanceToSmaAtrMax}
													class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
												/>
											</div>
										</div>

										<div class="border-t border-slate-800/80 pt-2">
											<div class="text-[10px] font-semibold uppercase tracking-wider text-sky-400 mb-1.5">
												Entry-Stop / Frequenz-Begrenzung (Kalendertage)
											</div>
											<div class="grid grid-cols-2 sm:grid-cols-3 gap-2">
												<div>
													<label for="adv-min-days-entries" class="block text-[10px] font-medium text-slate-400">Min. Tage zw. Entries</label>
													<input
														id="adv-min-days-entries"
														type="number"
														min="1"
														step="1"
														placeholder="Aus"
														bind:value={minDaysBetweenEntries}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
												<div>
													<label for="adv-max-entries-week" class="block text-[10px] font-medium text-slate-400">Max Entries / Woche</label>
													<input
														id="adv-max-entries-week"
														type="number"
														min="1"
														step="1"
														placeholder="Aus"
														bind:value={maxEntriesPerWeek}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
												<div>
													<label for="adv-max-entries-month" class="block text-[10px] font-medium text-slate-400">Max Entries / Monat</label>
													<input
														id="adv-max-entries-month"
														type="number"
														min="1"
														step="1"
														placeholder="Aus"
														bind:value={maxEntriesPerMonth}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
												<div>
													<label for="adv-cooldown-exit" class="block text-[10px] font-medium text-slate-400">Cooldown nach Exit (d)</label>
													<input
														id="adv-cooldown-exit"
														type="number"
														min="1"
														step="1"
														placeholder="Aus"
														bind:value={cooldownAfterExitDays}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
												<div>
													<label for="adv-cooldown-loss" class="block text-[10px] font-medium text-slate-400">Cooldown nach Verlust (d)</label>
													<input
														id="adv-cooldown-loss"
														type="number"
														min="1"
														step="1"
														placeholder="Aus"
														bind:value={cooldownAfterLossDays}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
												<div>
													<label for="adv-min-spot-move" class="block text-[10px] font-medium text-slate-400">Min. Kursbewegung (%)</label>
													<input
														id="adv-min-spot-move"
														type="number"
														min="0"
														step="0.5"
														placeholder="Aus"
														bind:value={minSpotMovePctSinceLastEntry}
														class="mt-1 w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder-slate-500"
													/>
												</div>
											</div>
											<div class="flex items-center gap-2 pt-2">
												<input
													type="checkbox"
													id="adv-require-signal-reset"
													bind:checked={requireSignalReset}
													class="rounded border-slate-700 bg-slate-950 text-sky-600 focus:ring-sky-500"
												/>
												<label for="adv-require-signal-reset" class="text-[11px] text-slate-300 cursor-pointer">
													Signal-Reset erforderlich (Flankenerkennung nach Entry)
												</label>
											</div>
										</div>

										<div class="flex items-center gap-2 pt-1">
											<input
												type="checkbox"
												id="closeOpenEndChk"
												bind:checked={closeOpenTradesOnEnd}
												class="rounded border-slate-700 bg-slate-950 text-sky-600 focus:ring-sky-500"
											/>
											<label for="closeOpenEndChk" class="text-[11px] text-slate-300 cursor-pointer">
												Offene Positionen am Periodenende automatisch schließen (<code class="text-[10px] text-sky-300">close_open_trades_on_end</code>)
											</label>
										</div>
									</div>
								{/if}
							</div>
						</div>
					</div>

					<!-- Section 2.5: Option Rolling Rules (logic-gated for UNDERLYING) -->
					{#if !isUnderlyingStrategy}
					<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
						<div class="flex items-center justify-between">
							<div class="flex items-center gap-2">
								<RotateCw class="h-4 w-4 text-amber-400" />
								<div>
									<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200 flex flex-wrap items-center gap-2">
										<span>Positionen Rollen (Option Rolling)</span>
										{#if useRolling}
											<span class="rounded bg-amber-500/20 border border-amber-500/30 px-1.5 py-0.5 text-[9px] font-bold text-amber-300 normal-case tracking-normal">
												Aktiv ({rollTrigger})
											</span>
										{/if}
									</h3>
									<p class="text-[10px] text-slate-400">
										Verteidigungs- und Anpassungsregeln bei Erreichen von DTE, Delta oder PnL Schwellen
									</p>
								</div>
							</div>
							<label class="relative inline-flex items-center cursor-pointer">
								<input type="checkbox" bind:checked={useRolling} class="sr-only peer" />
								<div class="w-9 h-5 bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-slate-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-amber-600"></div>
							</label>
						</div>

						{#if useRolling}
							<div class="mt-3 space-y-3 border-t border-slate-800 pt-3">
								<!-- Roll Trigger Selection -->
								<div class="grid grid-cols-2 gap-3 text-xs">
									<div>
										<span class="block text-[10px] font-medium text-slate-400 mb-1">Auslöser (Trigger Event)</span>
										<select
											bind:value={rollTrigger}
											class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
										>
											<option value="DTE">DTE Schwelle (&le; Tage)</option>
											<option value="PROFIT">Gewinn-Ziel (&ge; % Prämie)</option>
											<option value="LOSS">Verlust-Schwelle (&ge; % Prämie)</option>
											<option value="UNDERLYING_TOUCH">Underlying berührt Short Strike</option>
											<option value="DELTA">Short-Leg Delta (&ge; Wert)</option>
											<option value="CUSTOM">Benutzerdefinierte Regel (Formel)</option>
										</select>
									</div>

									<div>
										{#if rollTrigger === 'DTE'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Restlaufzeit Schwelle (Tage)</span>
											<input
												type="number"
												min="0"
												max="60"
												bind:value={rollTriggerVal}
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
											/>
											<span class="text-[9px] text-slate-500 block mt-0.5">Rollen wenn DTE &le; {rollTriggerVal}</span>
										{:else if rollTrigger === 'PROFIT'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Gewinn-Schwelle (%)</span>
											<input
												type="number"
												step="5"
												min="10"
												max="200"
												bind:value={rollTriggerVal}
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
											/>
											<span class="text-[9px] text-slate-500 block mt-0.5">Rollen wenn Gewinn &ge; {rollTriggerVal}%</span>
										{:else if rollTrigger === 'LOSS'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Verlust-Schwelle (%)</span>
											<input
												type="number"
												step="10"
												min="50"
												max="500"
												bind:value={rollTriggerVal}
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
											/>
											<span class="text-[9px] text-slate-500 block mt-0.5">Rollen wenn Verlust &ge; {rollTriggerVal}%</span>
										{:else if rollTrigger === 'DELTA'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Short Delta Schwelle</span>
											<input
												type="number"
												step="0.05"
												min="0.10"
												max="0.90"
												bind:value={rollTriggerVal}
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
											/>
											<span class="text-[9px] text-slate-500 block mt-0.5">Rollen wenn |Delta| &ge; {rollTriggerVal}</span>
										{:else if rollTrigger === 'UNDERLYING_TOUCH'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Bedingung</span>
											<div class="rounded border border-slate-800 bg-slate-950/60 px-2.5 py-2 text-[11px] text-slate-400">
												Löst aus sobald Kurs den Short-Strike berührt/durchbricht
											</div>
										{:else if rollTrigger === 'CUSTOM'}
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Custom Trigger Formel</span>
											<input
												type="text"
												bind:value={rollTriggerRule}
												placeholder="z.B. pnl/initial_premium > 0.5 and (price-sma(200))/atr(14) < 13"
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-amber-300 focus:border-amber-500 focus:outline-none"
											/>
										{/if}
									</div>
								</div>

								<!-- Roll Action Selection -->
								<div class="border-t border-slate-800/80 pt-2.5">
									<div class="grid grid-cols-2 gap-3 text-xs">
										<div>
											<span class="block text-[10px] font-medium text-slate-400 mb-1">Roll-Aktion</span>
											<select
												bind:value={rollAction}
												class="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
											>
												<option value="RECENTER">RECENTER (Strikes auf Ziel-Delta neu zentrieren)</option>
												<option value="ROLL_OUT">ROLL_OUT (Gleiche Strikes weiter in die Zukunft rollen)</option>
												<option value="ROLL_CREDIT">ROLL_CREDIT (Strikes nur für Net-Credit rollen)</option>
											</select>
										</div>

										<div class="space-y-2">
											{#if rollAction === 'RECENTER'}
												<div class="flex items-center gap-2 pt-1">
													<input
														type="checkbox"
														id="rollKeepExp"
														bind:checked={rollKeepExpiration}
														class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
													/>
													<label for="rollKeepExp" class="text-[11px] text-slate-300 cursor-pointer">
														Gleiche Verfallslaufzeit behalten (Keep Expiration)
													</label>
												</div>
											{/if}

											{#if !rollKeepExpiration}
												<div class="flex items-center justify-between gap-2">
													<div class="flex items-center gap-2">
														<input
															type="checkbox"
															id="overrideDteChk"
															bind:checked={overrideRollDte}
															class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
														/>
														<label for="overrideDteChk" class="text-[11px] text-slate-300 cursor-pointer">
															Neues Ziel-DTE
														</label>
													</div>
													{#if overrideRollDte}
														<input
															type="number"
															min="5"
															max="120"
															bind:value={rollTargetDte}
															class="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 font-mono focus:border-amber-500 focus:outline-none text-center"
														/>
													{/if}
												</div>
											{/if}

											{#if rollAction === 'RECENTER' || rollAction === 'ROLL_CREDIT'}
												<div class="flex items-center justify-between gap-2">
													<div class="flex items-center gap-2">
														<input
															type="checkbox"
															id="overrideDeltaChk"
															bind:checked={overrideRollDelta}
															class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
														/>
														<label for="overrideDeltaChk" class="text-[11px] text-slate-300 cursor-pointer">
															Neues Ziel-Delta
														</label>
													</div>
													{#if overrideRollDelta}
														<input
															type="number"
															step="0.05"
															min="0.05"
															max="0.50"
															bind:value={rollTargetDelta}
															class="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 font-mono focus:border-amber-500 focus:outline-none text-center"
														/>
													{/if}
												</div>
											{/if}
										</div>
									</div>

									<!-- Additional Guardrails for ROLL_CREDIT or General -->
									<div class="grid grid-cols-2 gap-3 text-xs mt-3 border-t border-slate-800/60 pt-2.5">
										<div class="space-y-2">
											<div class="flex items-center justify-between gap-2">
												<div class="flex items-center gap-2">
													<input
														type="checkbox"
														id="minRollPremChk"
														bind:checked={useMinRollPremium}
														class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
													/>
													<label for="minRollPremChk" class="text-[11px] text-slate-300 cursor-pointer">
														Mindest Net-Credit ($)
													</label>
												</div>
												{#if useMinRollPremium}
													<input
														type="number"
														step="0.05"
														min="0"
														bind:value={rollMinPremium}
														class="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 font-mono focus:border-amber-500 focus:outline-none text-center"
													/>
												{/if}
											</div>
										</div>

										<div class="space-y-2">
											{#if rollAction === 'ROLL_CREDIT'}
												<div class="flex items-center justify-between gap-2">
													<div class="flex items-center gap-2">
														<input
															type="checkbox"
															id="maxDeltaGuardrailChk"
															bind:checked={useMaxDeltaGuardrail}
															class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
														/>
														<label for="maxDeltaGuardrailChk" class="text-[11px] text-slate-300 cursor-pointer">
															Max Delta Guardrail
														</label>
													</div>
													{#if useMaxDeltaGuardrail}
														<input
															type="number"
															step="0.05"
															min="0.10"
															max="0.50"
															bind:value={rollMaxDelta}
															class="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 font-mono focus:border-amber-500 focus:outline-none text-center"
														/>
													{/if}
												</div>
												<div class="flex items-center justify-between gap-2">
													<div class="flex items-center gap-2">
														<input
															type="checkbox"
															id="maxTargetDteChk"
															bind:checked={useMaxTargetDteLimit}
															class="rounded border-slate-700 bg-slate-950 text-amber-600 focus:ring-amber-500"
														/>
														<label for="maxTargetDteChk" class="text-[11px] text-slate-300 cursor-pointer">
															Max Target DTE
														</label>
													</div>
													{#if useMaxTargetDteLimit}
														<input
															type="number"
															min="5"
															max="60"
															bind:value={rollMaxTargetDte}
															class="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200 font-mono focus:border-amber-500 focus:outline-none text-center"
														/>
													{/if}
												</div>
											{/if}
										</div>
									</div>
								</div>

								<!-- Multi-Rule List & Add Additional Roll Rule -->
								<div class="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2.5">
									<div class="flex flex-wrap items-center gap-1.5">
										<span class="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
											Aktive Roll-Regeln ({1 + additionalRollRules.length}):
										</span>
										<span class="rounded border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-300">
											#1 {rollTrigger} &rarr; {rollAction}
										</span>
										{#each additionalRollRules as rr, idx}
											<span class="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-200">
												<span>#{idx + 2} {rr.trigger_event} &rarr; {rr.roll_action}</span>
												<button
													type="button"
													onclick={() => removeAdditionalRollRule(idx)}
													title="Zusätzliche Roll-Regel entfernen"
													class="text-rose-400 hover:text-rose-300"
												>
													&times;
												</button>
											</span>
										{/each}
									</div>
									<button
										type="button"
										onclick={appendCurrentRuleAsAdditional}
										class="inline-flex items-center gap-1 rounded border border-amber-500/30 bg-amber-500/10 hover:bg-amber-500/20 px-2 py-1 text-[10px] font-medium text-amber-300 transition"
									>
										<Plus class="h-3 w-3" />
										<span>Weitere Roll-Regel merken</span>
									</button>
								</div>
							</div>
						{/if}
					</div>
					{/if}

					<!-- Section 2.6: Optional Portfolio & Position-Sizing Rebalancing -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
						<div class="flex items-center justify-between gap-3">
							<div class="flex items-center gap-2">
								<Sliders class="h-4 w-4 text-cyan-400" />
								<div>
									<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200 flex flex-wrap items-center gap-2">
										<span>Rebalancing (Optional)</span>
										{#if rebalanceEnabled}
											<span class="rounded bg-cyan-500/20 border border-cyan-500/30 px-1.5 py-0.5 text-[9px] font-bold text-cyan-300 normal-case tracking-normal">
												Aktiv ({rebalanceTriggerMode === 'DRIFT' ? `Drift ≥ ${rebalanceDriftThresholdPct ?? 10}%` : rebalanceFrequency})
											</span>
										{/if}
									</h3>
									<p class="text-[10px] text-slate-400">
										Optionale Allokations- &amp; Positionsgrößen-Anpassung (Underlying &amp; optional offene Optionen)
									</p>
								</div>
							</div>
							<label class="relative inline-flex items-center cursor-pointer shrink-0">
								<input type="checkbox" bind:checked={rebalanceEnabled} class="sr-only peer" />
								<div class="w-9 h-5 bg-slate-700 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-cyan-500"></div>
							</label>
						</div>

						{#if rebalanceEnabled}
							<div class="mt-3 pt-3 border-t border-slate-800 space-y-3">
								<div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
									<div>
										<label for="reb-trigger-mode" class="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
											Trigger-Modus
										</label>
										<select
											id="reb-trigger-mode"
											bind:value={rebalanceTriggerMode}
											onchange={() => {
												if ((rebalanceTriggerMode === 'DRIFT' || rebalanceTriggerMode === 'CALENDAR_OR_DRIFT') && (!rebalanceDriftThresholdPct || rebalanceDriftThresholdPct <= 0)) {
													rebalanceDriftThresholdPct = 10;
												}
											}}
											class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-cyan-500 focus:outline-none"
										>
											<option value="CALENDAR">Kalender (periodisch)</option>
											<option value="DRIFT">Drift-Threshold (sofort)</option>
											<option value="CALENDAR_OR_DRIFT">Kalender oder Drift</option>
										</select>
									</div>

									{#if rebalanceTriggerMode === 'CALENDAR' || rebalanceTriggerMode === 'CALENDAR_OR_DRIFT'}
										<div>
											<label for="reb-frequency" class="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
												Frequenz
											</label>
											<select
												id="reb-frequency"
												bind:value={rebalanceFrequency}
												class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-cyan-500 focus:outline-none"
											>
												<option value="WEEKLY">Wöchentlich</option>
												<option value="MONTHLY">Monatlich</option>
												<option value="QUARTERLY">Quartalsweise</option>
												<option value="YEARLY">Jährlich</option>
											</select>
										</div>
									{/if}

									<div>
										<label for="reb-drift-pct" class="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
											Rel. Drift-Schwelle (%) {rebalanceTriggerMode === 'CALENDAR' ? '(optional)' : ''}
										</label>
										<input
											id="reb-drift-pct"
											type="number"
											min="0"
											max="100"
											step="1"
											placeholder={rebalanceTriggerMode === 'CALENDAR' ? 'z.B. 10 (leer = immer)' : 'z.B. 10'}
											bind:value={rebalanceDriftThresholdPct}
											class="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
										/>
									</div>
								</div>

								<div class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2">
									<label class="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
										<input
											type="checkbox"
											bind:checked={rebalanceScaleOpenOptions}
											class="rounded border-slate-700 bg-slate-950 text-cyan-500 focus:ring-cyan-500"
										/>
										<span>Offene Options-Trades aktiv skalieren (Partial Close / Add-On)</span>
									</label>

									{#if rebalanceScaleOpenOptions}
										<div class="flex items-center gap-2">
											<label for="reb-min-dte" class="text-[11px] text-slate-400">
												Min. DTE für Aufstockung:
											</label>
											<input
												id="reb-min-dte"
												type="number"
												min="0"
												max="365"
												step="1"
												bind:value={rebalanceMinDteForScaleUp}
												class="w-16 rounded border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-xs text-white focus:border-cyan-500 focus:outline-none"
											/>
										</div>
									{/if}
								</div>
							</div>
						{/if}
					</div>

					<!-- Section 3: Composable Python Policy Drawer -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
						<div class="flex items-center justify-between">
							<div class="flex items-center gap-2">
								<Terminal class="h-4 w-4 text-emerald-400" />
								<div>
									<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
										Erweiterte Python Composable Policy {policyCode ? '(Aktiv)' : '(Optional)'}
									</h3>
									<p class="text-[10px] text-slate-400">
										Definiert agentische dynamische Rollen, VIX-Sizing oder Hedging-Regeln.
									</p>
								</div>
							</div>
							<div class="flex items-center gap-2">
								<button
									onclick={() => (showPolicyEditor = !showPolicyEditor)}
									class="rounded bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition"
								>
									{showPolicyEditor ? 'Editor schließen' : 'Editor öffnen'}
								</button>
							</div>
						</div>

						{#if showPolicyEditor}
							<div class="mt-3 space-y-2.5 border-t border-slate-800 pt-3">
								<div class="flex flex-wrap items-center justify-between gap-2">
									<div class="flex items-center gap-1.5">
										<span class="text-[10px] text-slate-400">Vorlagen:</span>
										<button
											onclick={() => loadPolicyTemplate('DELTA_ROLL')}
											class="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] text-sky-400 hover:bg-slate-700"
										>
											+ Delta Roll bei 0.30
										</button>
										<button
											onclick={() => loadPolicyTemplate('VIX_SIZING')}
											class="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] text-sky-400 hover:bg-slate-700"
										>
											+ VIX Regime Sizing
										</button>
										<button
											onclick={() => loadPolicyTemplate('DTE_DEFENSE')}
											class="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] text-sky-400 hover:bg-slate-700"
										>
											+ DTE Defense Exit
										</button>
										<button
											onclick={() => loadPolicyTemplate('NONE')}
											class="rounded bg-slate-800/80 px-2 py-0.5 text-[10px] text-rose-400 hover:bg-slate-700"
										>
											Entfernen
										</button>
									</div>

									<button
										onclick={validatePolicyCode}
										disabled={isValidatingPolicy}
										class="flex items-center gap-1.5 rounded bg-emerald-600/30 px-2.5 py-1 text-[11px] font-semibold text-emerald-400 hover:bg-emerald-600 hover:text-white transition"
									>
										{#if isValidatingPolicy}
											<RefreshCw class="h-3 w-3 animate-spin" />
										{:else}
											<ShieldCheck class="h-3.5 w-3.5" />
										{/if}
										Syntax & Pre-Flight prüfen
									</button>
								</div>

								<textarea
									bind:value={policyCode}
									rows="6"
									placeholder="# Schreibe eine Composable Policy Klasse (AdjustmentPolicy, SizingPolicy oder FilterPolicy)&#10;class MyDefensePolicy:&#10;    def evaluate(self, trade, quote_date, chain, market_data):&#10;        return []"
									class="w-full rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-emerald-400 placeholder-slate-600 focus:border-sky-500 focus:outline-none"
								></textarea>

								{#if policyValidationStatus}
									<div
										class="flex items-center gap-2 rounded-md p-2 text-xs {policyValidationStatus.valid
											? 'bg-emerald-950/40 text-emerald-300 border border-emerald-500/30'
											: 'bg-rose-950/40 text-rose-300 border border-rose-500/30'}"
									>
										{#if policyValidationStatus.valid}
											<Check class="h-4 w-4 text-emerald-400" />
										{:else}
											<CircleAlert class="h-4 w-4 text-rose-400" />
										{/if}
										<span>{policyValidationStatus.message}</span>
									</div>
								{/if}
							</div>
						{/if}
					</div>

					<!-- Section 4: KPI Performance Cards -->
					{#if backtestMetrics}
						<div class="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2.5">
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">Sharpe Ratio</div>
								<div class="mt-1 text-base font-bold text-sky-400">
									{backtestMetrics.sharpe_ratio?.toFixed(2) || '0.00'}
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">CAGR</div>
								<div class="mt-1 text-base font-bold text-emerald-400">
									{(backtestMetrics.cagr ?? backtestMetrics.annualized_return_pct)?.toFixed(1) || '0.0'}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">Max Drawdown</div>
								<div class="mt-1 text-base font-bold text-rose-400">
									{backtestMetrics.max_drawdown_pct?.toFixed(1) || '0.0'}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">Win Rate</div>
								<div class="mt-1 text-base font-bold text-amber-400">
									{(backtestMetrics.win_rate_pct ?? (backtestMetrics.win_rate ? backtestMetrics.win_rate * 100 : 0))?.toFixed(0)}%
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">Profit Factor</div>
								<div class="mt-1 text-base font-bold text-slate-200">
									{backtestMetrics.profit_factor ? backtestMetrics.profit_factor.toFixed(2) : '-'}
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">Trades (W/L)</div>
								<div class="mt-1 text-base font-bold text-slate-200">
									{backtestMetrics.total_trades || 0}
									<span class="text-[10px] text-slate-500 font-normal">
										({backtestMetrics.wins || 0}/{backtestMetrics.losses || 0})
									</span>
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">&Oslash; PnL / Trade</div>
								<div class="mt-1 text-base font-bold {backtestMetrics.average_trade_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
									${backtestMetrics.average_trade_pnl?.toFixed(0) || '0'}
								</div>
							</div>
							<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-3 text-center shadow-lg">
								<div class="text-[9px] uppercase font-bold text-slate-400">&Oslash; Haltezeit</div>
								<div class="mt-1 text-base font-bold text-slate-300">
									{backtestMetrics.average_hold_days?.toFixed(1) || '0'}d
								</div>
							</div>
						</div>

						<!-- Section 4a-bis: Sub-Strategy Attribution Breakdown (Composite Only) -->
						{#if backtestMetrics.sub_strategy_metrics && Object.keys(backtestMetrics.sub_strategy_metrics).length > 1}
							<div class="rounded-xl border border-purple-900/50 bg-slate-900/90 p-4 shadow-xl space-y-2.5">
								<div class="flex items-center justify-between border-b border-slate-800 pb-2">
									<div class="flex items-center gap-2">
										<Layers class="h-4 w-4 text-purple-400" />
										<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
											🧩 Sub-Strategie Performance-Attribution
										</h3>
									</div>
									<span class="text-[11px] text-slate-400">
										Aufschlüsselung des Gesamtportfolios nach Teilstrategie
									</span>
								</div>
								<div class="overflow-x-auto">
									<table class="w-full text-left text-xs font-mono">
										<thead class="text-[10px] uppercase text-slate-400 border-b border-slate-800 font-sans">
											<tr>
												<th class="p-2">Sub-Strategie</th>
												<th class="p-2">Allokation</th>
												<th class="p-2">Trades (W/L)</th>
												<th class="p-2">Win Rate</th>
												<th class="p-2">Profit Factor</th>
												<th class="p-2">&Oslash; PnL / Trade</th>
												<th class="p-2 text-right">Gesamt-PnL ($)</th>
											</tr>
										</thead>
										<tbody class="divide-y divide-slate-800/60">
											{#each Object.entries(backtestMetrics.sub_strategy_metrics) as [subId, sm]}
												{@const sMetric = sm as any}
												<tr class="hover:bg-slate-800/40">
													<td class="p-2 font-sans font-semibold text-purple-300">
														{sMetric.name || subId}
													</td>
													<td class="p-2 text-slate-300">
														{Math.round((sMetric.allocation_pct ?? 0.5) * 100)}%
													</td>
													<td class="p-2 text-slate-200">
														{sMetric.total_trades ?? 0}
														<span class="text-[10px] text-slate-500">({sMetric.wins ?? 0}/{sMetric.losses ?? 0})</span>
													</td>
													<td class="p-2 text-amber-400">
														{Number(sMetric.win_rate_pct ?? 0).toFixed(0)}%
													</td>
													<td class="p-2 text-slate-300">
														{sMetric.profit_factor ? Number(sMetric.profit_factor).toFixed(2) : '-'}
													</td>
													<td class="p-2 {(sMetric.average_trade_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
														${Number(sMetric.average_trade_pnl ?? 0).toFixed(0)}
													</td>
													<td class="p-2 text-right font-bold {(sMetric.total_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
														{(sMetric.total_pnl ?? 0) >= 0 ? '+' : ''}${Number(sMetric.total_pnl ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
													</td>
												</tr>
											{/each}
										</tbody>
									</table>
								</div>
							</div>
						{/if}

						<!-- Section 4a-ter: Rebalancing Summary & Event Log -->
						{#if backtestMetrics.rebalance_summary}
							{@const rebSum = backtestMetrics.rebalance_summary}
							{@const rebEvents = Array.isArray(backtestMetrics.rebalance_events) ? backtestMetrics.rebalance_events : []}
							<div class="rounded-xl border border-cyan-900/50 bg-slate-900/90 p-4 shadow-xl space-y-3">
								<div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
									<div class="flex items-center gap-2">
										<Sliders class="h-4 w-4 text-cyan-400" />
										<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
											Rebalancing-Auswertung
										</h3>
									</div>
									{#if rebEvents.length > 0}
										<button
											type="button"
											onclick={() => (showRebalanceEvents = !showRebalanceEvents)}
											class="rounded border border-cyan-500/30 bg-cyan-500/10 hover:bg-cyan-500/20 px-2 py-0.5 text-[11px] font-medium text-cyan-300 transition"
										>
											{showRebalanceEvents ? 'Events ausblenden' : `Event-Log anzeigen (${rebEvents.length})`}
										</button>
									{/if}
								</div>

								<div class="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs font-mono">
									<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
										<div class="font-sans text-[10px] uppercase text-slate-400">Events (Tage)</div>
										<div class="mt-0.5 text-sm font-bold text-cyan-300">
											{rebSum.total_events} <span class="text-[11px] font-normal text-slate-400">({rebSum.rebalance_days}d)</span>
										</div>
									</div>
									<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
										<div class="font-sans text-[10px] uppercase text-slate-400">Trim / Top-Up</div>
										<div class="mt-0.5 text-sm font-bold text-slate-200">
											<span class="text-amber-400">{rebSum.trim_count}</span> / <span class="text-emerald-400">{rebSum.top_up_count}</span>
										</div>
									</div>
									<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
										<div class="font-sans text-[10px] uppercase text-slate-400">Turnover</div>
										<div class="mt-0.5 text-sm font-bold text-slate-200">
											${Number(rebSum.total_turnover ?? 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
										</div>
									</div>
									<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
										<div class="font-sans text-[10px] uppercase text-slate-400">Slippage-Kosten</div>
										<div class="mt-0.5 text-sm font-bold text-rose-400">
											${Number(rebSum.total_slippage_cost ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
										</div>
									</div>
									<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
										<div class="font-sans text-[10px] uppercase text-slate-400">Real. Teil-PnL</div>
										<div class="mt-0.5 text-sm font-bold {(rebSum.total_realized_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
											{(rebSum.total_realized_pnl ?? 0) >= 0 ? '+' : ''}${Number(rebSum.total_realized_pnl ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
										</div>
									</div>
								</div>

								{#if showRebalanceEvents && rebEvents.length > 0}
									<div class="overflow-x-auto max-h-64 overflow-y-auto border-t border-slate-800 pt-2">
										<table class="w-full text-left text-[11px] font-mono">
											<thead class="text-[10px] uppercase text-slate-400 border-b border-slate-800 font-sans sticky top-0 bg-slate-900">
												<tr>
													<th class="p-1.5">Datum</th>
													<th class="p-1.5">Strategie</th>
													<th class="p-1.5">Trigger</th>
													<th class="p-1.5">Aktion</th>
													<th class="p-1.5">Einheiten</th>
													<th class="p-1.5">Drift</th>
													<th class="p-1.5 text-right">Turnover</th>
													<th class="p-1.5 text-right">Real. PnL</th>
												</tr>
											</thead>
											<tbody class="divide-y divide-slate-800/60">
												{#each rebEvents as ev}
													<tr class="hover:bg-slate-800/40">
														<td class="p-1.5 text-slate-300">{ev.date}</td>
														<td class="p-1.5 font-sans text-slate-200">{ev.strategy_name || ev.strategy_id}</td>
														<td class="p-1.5 text-slate-400">{ev.trigger}</td>
														<td class="p-1.5">
															<span class="rounded px-1.5 py-0.5 text-[10px] font-bold {ev.action === 'TRIM' ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300'}">
																{ev.action}
															</span>
														</td>
														<td class="p-1.5 text-slate-200">
															{ev.units_before} &rarr; {ev.units_after}
															<span class="text-slate-400">({ev.delta_units > 0 ? `+${ev.delta_units}` : ev.delta_units})</span>
														</td>
														<td class="p-1.5 text-slate-300">
															{ev.drift_before_pct}% &rarr; {ev.drift_after_pct}%
														</td>
														<td class="p-1.5 text-right text-slate-300">
															${Number(ev.turnover ?? 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
														</td>
														<td class="p-1.5 text-right {(ev.realized_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
															{(ev.realized_pnl ?? 0) >= 0 ? '+' : ''}${Number(ev.realized_pnl ?? 0).toFixed(2)}
														</td>
													</tr>
												{/each}
											</tbody>
										</table>
									</div>
								{/if}
							</div>
						{/if}

						<!-- Section 4b: Underlying Buy & Hold Benchmark Comparison -->
						{#if backtestMetrics.benchmark}
							{@const bm = backtestMetrics.benchmark}
							{@const stratCagr = backtestMetrics.cagr ?? backtestMetrics.annualized_return_pct ?? 0}
							{@const stratTot = backtestMetrics.total_return_pct ?? 0}
							{@const stratDd = backtestMetrics.max_drawdown_pct ?? 0}
							{@const stratSharpe = backtestMetrics.sharpe_ratio ?? 0}
							{@const stratSortino = backtestMetrics.sortino_ratio ?? 0}
							{@const stratVol = backtestMetrics.annualized_volatility_pct ?? 0}
							{@const stratFinal = backtestMetrics.final_equity ?? initialCapital}
							{@const bmFinal = bm.final_equity ?? initialCapital}
							{@const dollarAlpha = stratFinal - bmFinal}
							<div class="rounded-xl border border-indigo-900/50 bg-gradient-to-br from-slate-900 via-slate-900/95 to-indigo-950/20 p-4 shadow-xl">
								<div class="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
									<div class="flex items-center gap-2.5">
										<div class="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
											<Scale class="h-4 w-4" />
										</div>
										<div>
											<div class="flex items-center gap-2">
												<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
													Underlying Buy & Hold Benchmark Vergleich ({bm.symbol || dataSymbol || 'SPX'})
												</h3>
												<span class="rounded bg-indigo-500/10 px-2 py-0.5 text-[10px] font-semibold text-indigo-400 border border-indigo-500/20">
													Basis: ${initialCapital.toLocaleString()} Investition
												</span>
											</div>
											<p class="text-[11px] text-slate-400">
												Was wäre gewesen, wenn das Kapital einfach im Basisinstrument gehalten worden wäre?
												{#if bm.start_price && bm.end_price}
													<span class="text-slate-500 ml-1">
														({bm.symbol}: ${bm.start_price.toLocaleString()} &rarr; ${bm.end_price.toLocaleString()}, {bm.total_return_pct >= 0 ? '+' : ''}{bm.total_return_pct.toFixed(1)}%)
													</span>
												{/if}
											</p>
										</div>
									</div>

									<div class="flex items-center gap-2">
										{#if bm.alpha_cagr !== undefined}
											<div class="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-bold border {bm.alpha_cagr >= 0 ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20' : 'bg-rose-500/10 text-rose-400 border-rose-500/20'}">
												<span>{bm.alpha_cagr >= 0 ? 'Alpha:' : 'Rendite:'}</span>
												<span>{bm.alpha_cagr >= 0 ? '+' : ''}{bm.alpha_cagr.toFixed(1)}% p.a.</span>
											</div>
										{/if}
										{#if bm.max_drawdown_delta !== undefined}
											<div class="flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-bold border {bm.max_drawdown_delta >= 0 ? 'bg-sky-500/10 text-sky-400 border-sky-500/20' : 'bg-slate-800 text-slate-300 border-slate-700'}">
												<span>Drawdown:</span>
												<span>{bm.max_drawdown_delta >= 0 ? '+' : ''}{bm.max_drawdown_delta.toFixed(1)}% {bm.max_drawdown_delta >= 0 ? 'besser' : 'höher'}</span>
											</div>
										{/if}
									</div>
								</div>

								<!-- Side-by-Side Metric Comparison Table -->
								<div class="overflow-x-auto">
									<table class="w-full text-left text-xs">
										<thead>
											<tr class="border-b border-slate-800/80 text-[10px] uppercase font-bold text-slate-400">
												<th class="py-2 px-3">Performance-Metrik</th>
												<th class="py-2 px-3 text-emerald-400">Optionen-Strategie</th>
												<th class="py-2 px-3 text-indigo-400">{bm.symbol || 'SPX'} Buy & Hold</th>
												<th class="py-2 px-3 text-right">Differenz / Outperformance (Alpha)</th>
											</tr>
										</thead>
										<tbody class="divide-y divide-slate-800/40">
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													CAGR (Jahresrendite p.a.)
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-emerald-400">
													{stratCagr.toFixed(1)}%
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-400">
													{bm.cagr?.toFixed(1) || '0.0'}%
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.alpha_cagr >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{bm.alpha_cagr >= 0 ? '+' : ''}{bm.alpha_cagr?.toFixed(1) || '0.0'}% p.a.
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Gesamtrendite (Total Return)
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-emerald-400">
													{stratTot.toFixed(1)}%
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-400">
													{bm.total_return_pct?.toFixed(1) || '0.0'}%
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.alpha_total_return >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{bm.alpha_total_return >= 0 ? '+' : ''}{bm.alpha_total_return?.toFixed(1) || '0.0'}%
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Maximaler Drawdown (MaxDD)
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-rose-400">
													{stratDd.toFixed(1)}%
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-rose-400/80">
													{bm.max_drawdown_pct?.toFixed(1) || '0.0'}%
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.max_drawdown_delta >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{bm.max_drawdown_delta >= 0 ? '+' : ''}{bm.max_drawdown_delta?.toFixed(1) || '0.0'}% {bm.max_drawdown_delta >= 0 ? 'weniger Drawdown' : 'höheres Risiko'}
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Sharpe Ratio
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-sky-400">
													{stratSharpe.toFixed(2)}
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-400">
													{bm.sharpe_ratio?.toFixed(2) || '0.00'}
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.sharpe_delta >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{bm.sharpe_delta >= 0 ? '+' : ''}{bm.sharpe_delta?.toFixed(2) || '0.00'} Sharpe-Edge
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Sortino Ratio
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-slate-300">
													{stratSortino.toFixed(2)}
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-300">
													{bm.sortino_ratio?.toFixed(2) || '0.00'}
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.sortino_delta >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{bm.sortino_delta >= 0 ? '+' : ''}{bm.sortino_delta?.toFixed(2) || '0.00'}
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Annualisierte Volatilität
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-slate-300">
													{stratVol.toFixed(1)}%
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-300">
													{bm.annualized_volatility_pct?.toFixed(1) || '0.0'}%
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {bm.volatility_delta <= 0 ? 'text-emerald-400' : 'text-amber-400'}">
													{bm.volatility_delta >= 0 ? '+' : ''}{bm.volatility_delta?.toFixed(1) || '0.0'}% Volatilität
												</td>
											</tr>
											<tr class="hover:bg-slate-800/30 transition bg-slate-800/20">
												<td class="py-2.5 px-3 font-semibold text-slate-200">
													Endkapital (Final Equity)
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-emerald-400">
													${stratFinal.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
												</td>
												<td class="py-2.5 px-3 font-mono font-bold text-indigo-400">
													${bmFinal.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })}
												</td>
												<td class="py-2.5 px-3 text-right font-mono font-bold {dollarAlpha >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{dollarAlpha >= 0 ? '+' : ''}${dollarAlpha.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} Netto-Vorsprung
												</td>
											</tr>
										</tbody>
									</table>
								</div>
							</div>
						{/if}
					{/if}

					<!-- Section 4c: On-Demand Historical Shock Stress Test -->
					{#if stressTestError}
						<div class="rounded-xl border border-rose-500/40 bg-rose-950/30 p-3.5 text-xs text-rose-300 flex items-center justify-between">
							<div class="flex items-center gap-2">
								<CircleAlert class="h-4 w-4 text-rose-400 shrink-0" />
								<span><strong>Stresstest Fehler:</strong> {stressTestError}</span>
							</div>
							<button onclick={() => (stressTestError = null)} class="text-slate-400 hover:text-white">
								<X class="h-4 w-4" />
							</button>
						</div>
					{/if}

					{#if stressTestResults && stressTestResults.length > 0}
						<div class="rounded-xl border border-amber-500/30 bg-slate-900/90 p-4 shadow-xl">
							<div class="mb-3 flex items-start justify-between gap-2 border-b border-slate-800 pb-2.5">
								<div class="flex items-start gap-2 min-w-0">
									<div class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-amber-500/10 text-amber-400 border border-amber-500/20">
										<Flame class="h-4 w-4" />
									</div>
									<div class="min-w-0">
										<div class="flex flex-wrap items-center gap-2">
											<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
												Historischer Schock-Stresstest (Gauntlet)
											</h3>
											<span class="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-amber-300">
												Basis: ${Number(stressTestResults[0]?.initial_capital || initialCapital).toLocaleString()} Startkapital
											</span>
											<span class="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-300">
												+{Number(stressTestResults[0]?.warmup_days ?? 45)}T Warm-up
											</span>
										</div>
										<p class="text-[11px] text-slate-400">
											Tail-Risk-Prüfung über 3 Krisenregime inkl. Vorlauf-Phase (Messung von Return &amp; MaxDD ab Krisenstart)
										</p>
									</div>
								</div>
								<button
									type="button"
									onclick={() => (stressTestResults = null)}
									class="shrink-0 rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white transition"
									title="Stresstest-Ergebnisse ausblenden"
								>
									<X class="h-4 w-4" />
								</button>
							</div>

							<div class="grid grid-cols-1 md:grid-cols-3 gap-3">
								{#each stressTestResults as sr}
									{@const hasError = typeof sr.status === 'string' && sr.status.startsWith('ERROR')}
									{@const noTrades = !hasError && (sr.status === 'NO_DATA' || (sr.trades_count || 0) === 0)}
									<div class="rounded-lg border border-slate-800 bg-slate-950/70 p-3 flex flex-col justify-between">
										<div>
											<div class="flex items-center justify-between gap-2 mb-1">
												<span class="text-xs font-bold text-white">{sr.shock_name}</span>
												{#if hasError}
													<span class="rounded bg-rose-500/20 px-1.5 py-0.5 text-[9px] font-bold text-rose-300 border border-rose-500/30">ERROR</span>
												{:else if noTrades}
													<span class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] font-semibold text-slate-400 border border-slate-700">0 Trades</span>
												{:else}
													<span class="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] font-bold text-emerald-300 border border-emerald-500/30">{sr.trades_count} Trades</span>
												{/if}
											</div>
											<div class="text-[10px] font-mono text-slate-500 mb-2.5">
												{sr.start_date} &rarr; {sr.end_date}
											</div>
										</div>

										{#if hasError}
											<div class="text-[11px] text-rose-300 break-words">{sr.status}</div>
										{:else if noTrades}
											<div class="text-[11px] text-slate-500 italic">
												Keine Trades ausgeführt (fehlende Optionsdaten für dieses Jahr oder Filter zu strikt).
											</div>
										{:else}
											<div class="grid grid-cols-2 gap-2 font-mono text-xs border-t border-slate-800/80 pt-2">
												<div>
													<span class="block font-sans text-[10px] text-slate-400">Return</span>
													<span class="font-bold {sr.return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
														{sr.return_pct >= 0 ? '+' : ''}{Number(sr.return_pct).toFixed(2)}%
													</span>
												</div>
												<div>
													<span class="block font-sans text-[10px] text-slate-400">Max Drawdown</span>
													<span class="font-bold text-rose-400">
														{Number(sr.max_drawdown_pct).toFixed(2)}%
													</span>
												</div>
											</div>
										{/if}
									</div>
								{/each}
							</div>
						</div>
					{/if}

					<!-- Section 5: Interactive Equity Curve Chart -->
					{#if equityCurve.length > 1}
						<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
							<div class="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
								<div class="flex items-center gap-3">
									<div class="flex items-center gap-2">
										<TrendingUp class="h-4 w-4 text-emerald-400" />
										<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
											Portfolio Equity Progression
										</h3>
									</div>

									<!-- Legend & Overlay Toggle -->
									<div class="flex items-center gap-2 pl-3 border-l border-slate-800">
										<span class="flex items-center gap-1.5 text-[11px] font-semibold text-emerald-400">
											<span class="inline-block w-3 h-0.5 bg-emerald-400 rounded-full"></span>
											Strategie
										</span>
										{#if hasBenchmarkData}
											<button
												type="button"
												onclick={() => (showBenchmark = !showBenchmark)}
												class="flex items-center gap-1.5 rounded px-2 py-0.5 text-[11px] font-semibold transition border {showBenchmark ? 'bg-indigo-500/20 text-indigo-300 border-indigo-500/30' : 'bg-slate-800 text-slate-500 border-slate-700 hover:text-slate-300'}"
												title="Underlying Buy & Hold Kurve an/ausschalten"
											>
												<span class="inline-block w-3 h-0.5 border-t-2 border-dashed border-indigo-400"></span>
												{dataSymbol || 'SPX'} Buy & Hold
												<span class="text-[9px] uppercase ml-0.5 opacity-70">({showBenchmark ? 'AN' : 'AUS'})</span>
											</button>
										{/if}
									</div>
								</div>

								{#if hoveredIndex !== null && equityCurve[hoveredIndex]}
									{@const hPoint = equityCurve[hoveredIndex]}
									{@const hDd = drawdownPoints[hoveredIndex]}
									<div class="flex flex-wrap items-center gap-3 font-mono text-xs">
										<span class="text-slate-400">{hPoint.quote_date}:</span>
										<span class="font-bold text-emerald-400">
											Strategie: ${hPoint.total_equity.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
										</span>
										{#if hDd}
											<span class="font-bold text-rose-400">
												DD: {hDd.stratDd.toFixed(2)}%
											</span>
										{/if}
										{#if showBenchmark && hPoint.underlying_equity !== null && hPoint.underlying_equity !== undefined}
											<span class="font-bold text-indigo-400">
												B&H: ${hPoint.underlying_equity.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
												{#if hDd && hDd.bnhDd !== null}
													({hDd.bnhDd.toFixed(1)}% DD)
												{/if}
											</span>
											{@const diff = hPoint.total_equity - hPoint.underlying_equity}
											<span class="font-bold {diff >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
												({diff >= 0 ? '+' : ''}${diff.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} Alpha)
											</span>
										{/if}
									</div>
								{:else}
									<div class="text-[11px] text-slate-500">Bewege den Cursor über die Kurve für Details</div>
								{/if}
							</div>

							<div class="relative w-full overflow-hidden">
								<svg
									viewBox="0 0 {svgWidth} {svgHeight}"
									class="w-full h-44 overflow-visible"
									role="img"
									aria-label="Portfolio Equity Progression Chart"
									onmouseleave={() => (hoveredIndex = null)}
								>
									<defs>
										<linearGradient id="equityGrad" x1="0" y1="0" x2="0" y2="1">
											<stop offset="0%" stop-color="#10b981" stop-opacity="0.25" />
											<stop offset="100%" stop-color="#10b981" stop-opacity="0.0" />
										</linearGradient>
									</defs>

									<!-- Initial Capital Dashed Baseline -->
									{#if baselineY >= 0 && baselineY <= svgHeight}
										<line
											x1="0"
											y1={baselineY}
											x2={svgWidth}
											y2={baselineY}
											stroke="#475569"
											stroke-dasharray="4 4"
											stroke-width="1"
										/>
									{/if}

									<!-- Area fill -->
									<path d={areaString} fill="url(#equityGrad)" />

									<!-- Buy & Hold Benchmark Line (Indigo Dashed) -->
									{#if bnhPathString}
										<path
											d={bnhPathString}
											fill="none"
											stroke="#818cf8"
											stroke-width="2"
											stroke-dasharray="4 3"
											stroke-linecap="round"
										/>
									{/if}

									<!-- Strategy Line stroke (Emerald Solid) -->
									<path d={pathString} fill="none" stroke="#10b981" stroke-width="2" stroke-linecap="round" />

									<!-- Hover interactive vertical line and points -->
									{#if hoveredIndex !== null && chartPoints[hoveredIndex]}
										<line
											x1={chartPoints[hoveredIndex].x}
											y1="0"
											x2={chartPoints[hoveredIndex].x}
											y2={svgHeight}
											stroke="#38bdf8"
											stroke-width="1"
											stroke-dasharray="2 2"
										/>
										<!-- Benchmark point -->
										{#if showBenchmark && chartPoints[hoveredIndex].bnhY !== null}
											<circle
												cx={chartPoints[hoveredIndex].x}
												cy={chartPoints[hoveredIndex].bnhY}
												r="4"
												fill="#818cf8"
												stroke="#0f172a"
												stroke-width="2"
											/>
										{/if}
										<!-- Strategy point -->
										<circle
											cx={chartPoints[hoveredIndex].x}
											cy={chartPoints[hoveredIndex].y}
											r="4"
											fill="#10b981"
											stroke="#0f172a"
											stroke-width="2"
										/>
									{/if}

									<!-- Hover trigger bars across the SVG -->
									{#each chartPoints as p, i}
										<rect
											role="presentation"
											aria-hidden="true"
											x={Math.max(0, p.x - svgWidth / chartPoints.length / 2)}
											y="0"
											width={svgWidth / chartPoints.length}
											height={svgHeight}
											fill="transparent"
											onmouseenter={() => (hoveredIndex = i)}
										/>
									{/each}
								</svg>
							</div>

							<!-- Synchronized Underwater / Drawdown Curve -->
							{#if drawdownPoints.length > 1}
								<div class="mt-3 border-t border-slate-800/80 pt-2.5">
									<div class="mb-1.5 flex items-center justify-between text-[10px]">
										<span class="font-bold uppercase tracking-wider text-rose-400">
											Drawdown / Underwater-Kurve (%)
										</span>
										<span class="font-mono text-slate-400">
											Min: <strong class="text-rose-400">{Math.min(...drawdownSeries.map((d) => d.stratDd), 0).toFixed(2)}%</strong>
										</span>
									</div>
									<div class="relative w-full overflow-hidden">
										<svg
											viewBox="0 0 {svgWidth} {ddSvgHeight}"
											class="w-full h-24 overflow-visible"
											role="img"
											aria-label="Portfolio Drawdown Underwater Chart"
											onmouseleave={() => (hoveredIndex = null)}
										>
											<defs>
												<linearGradient id="drawdownGrad" x1="0" y1="0" x2="0" y2="1">
													<stop offset="0%" stop-color="#f43f5e" stop-opacity="0.05" />
													<stop offset="100%" stop-color="#f43f5e" stop-opacity="0.32" />
												</linearGradient>
											</defs>

											<!-- 0% High-Water-Mark Baseline -->
											<line
												x1="0"
												y1="8"
												x2={svgWidth}
												y2="8"
												stroke="#475569"
												stroke-dasharray="4 4"
												stroke-width="1"
											/>

											<!-- Strategy Drawdown Area & Line -->
											<path d={ddAreaString} fill="url(#drawdownGrad)" />
											{#if bnhDdPathString}
												<path
													d={bnhDdPathString}
													fill="none"
													stroke="#818cf8"
													stroke-width="1.5"
													stroke-dasharray="4 3"
													stroke-linecap="round"
												/>
											{/if}
											<path d={ddPathString} fill="none" stroke="#f43f5e" stroke-width="1.75" stroke-linecap="round" />

											{#if hoveredIndex !== null && drawdownPoints[hoveredIndex]}
												<line
													x1={drawdownPoints[hoveredIndex].x}
													y1="0"
													x2={drawdownPoints[hoveredIndex].x}
													y2={ddSvgHeight}
													stroke="#38bdf8"
													stroke-width="1"
													stroke-dasharray="2 2"
												/>
												{#if showBenchmark && drawdownPoints[hoveredIndex].bnhY !== null}
													<circle
														cx={drawdownPoints[hoveredIndex].x}
														cy={drawdownPoints[hoveredIndex].bnhY}
														r="3.5"
														fill="#818cf8"
														stroke="#0f172a"
														stroke-width="1.5"
													/>
												{/if}
												<circle
													cx={drawdownPoints[hoveredIndex].x}
													cy={drawdownPoints[hoveredIndex].y}
													r="3.5"
													fill="#f43f5e"
													stroke="#0f172a"
													stroke-width="1.5"
												/>
											{/if}

											{#each drawdownPoints as p, i}
												<rect
													x={Math.max(0, p.x - svgWidth / drawdownPoints.length / 2)}
													y="0"
													width={svgWidth / drawdownPoints.length}
													height={ddSvgHeight}
													fill="transparent"
													role="presentation"
													onmouseenter={() => (hoveredIndex = i)}
												/>
											{/each}
										</svg>
									</div>
								</div>
							{/if}
						</div>
					{/if}

					<!-- Section 6: Trade Log Table -->
					<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
						<div class="mb-3 flex items-center justify-between border-b border-slate-800 pb-2">
							<div class="flex items-center gap-2">
								<h3 class="text-xs font-bold uppercase tracking-wider text-slate-200">
									Trade Logs ({filteredTrades.length} / {trades.length})
								</h3>
							</div>

							<!-- Filter Chips -->
							<div class="flex flex-wrap items-center gap-1.5">
								{#if availableTradeStrategies.length > 1}
									<select
										bind:value={tradesStrategyFilter}
										class="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[10px] font-semibold text-purple-300"
									>
										<option value="ALL">Alle Sub-Strategien</option>
										{#each availableTradeStrategies as st}
											<option value={st.id}>{st.name}</option>
										{/each}
									</select>
								{/if}
								<button
									onclick={() => (tradesFilter = 'ALL')}
									class="rounded px-2.5 py-1 text-[10px] font-semibold transition {tradesFilter ===
									'ALL'
										? 'bg-slate-700 text-white'
										: 'text-slate-400 hover:text-white'}"
								>
									Alle
								</button>
								<button
									onclick={() => (tradesFilter = 'WINS')}
									class="rounded px-2.5 py-1 text-[10px] font-semibold transition {tradesFilter ===
									'WINS'
										? 'bg-emerald-600/30 text-emerald-400'
										: 'text-slate-400 hover:text-white'}"
								>
									Gewinner
								</button>
								<button
									onclick={() => (tradesFilter = 'LOSSES')}
									class="rounded px-2.5 py-1 text-[10px] font-semibold transition {tradesFilter ===
									'LOSSES'
										? 'bg-rose-600/30 text-rose-400'
										: 'text-slate-400 hover:text-white'}"
								>
									Verlierer
								</button>
							</div>
						</div>

						<div class="max-h-96 overflow-auto">
							<table class="w-full text-left text-xs">
								<thead class="sticky top-0 bg-slate-900 text-[10px] uppercase text-slate-400 border-b border-slate-800">
									<tr>
										<th class="p-2">Trade ID</th>
										<th class="p-2">Einstieg</th>
										<th class="p-2">Ausstieg</th>
										<th class="p-2">PnL ($)</th>
										<th class="p-2">Return (%)</th>
										<th class="p-2">Ausstiegsgrund</th>
									</tr>
								</thead>
								<tbody class="divide-y divide-slate-800/60 font-mono text-[11px]">
									{#each filteredTrades as t}
										{@const hasLegs = Array.isArray(t.legs) && t.legs.length > 0}
										{@const isExpanded = !!expandedTradeIds[t.id]}
										<tr
											onclick={() => hasLegs && toggleTradeRow(t.id)}
											class="hover:bg-slate-800/40 {hasLegs ? 'cursor-pointer' : ''} {isExpanded ? 'bg-slate-800/30' : ''}"
										>
											<td class="p-2 text-slate-300 font-sans">
												<div class="flex items-center gap-1.5 flex-wrap">
													{#if hasLegs}
														<span class="text-slate-400">
															{#if isExpanded}
																<ChevronUp class="h-3.5 w-3.5 text-sky-400" />
															{:else}
																<ChevronDown class="h-3.5 w-3.5" />
															{/if}
														</span>
													{/if}
													<span>{t.id}</span>
													{#if t.strategy_id && t.strategy_id !== 'main'}
														<span class="rounded bg-purple-500/15 px-1.5 py-0.5 text-[9px] font-sans font-semibold text-purple-300 border border-purple-500/30">
															{t.strategy_name || t.strategy_id}
														</span>
													{/if}
													{#if hasLegs}
														<span class="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] font-mono text-slate-400 border border-slate-700">
															{t.legs.length} {t.legs.length === 1 ? 'Leg' : 'Legs'}
														</span>
													{/if}
													{#if t.rolled_from}
														<span class="rounded bg-amber-500/15 px-1 py-0.5 text-[9px] font-mono text-amber-300 border border-amber-500/30" title={`Gerollt von Trade ${t.rolled_from}`}>
															&larr; {t.rolled_from}
														</span>
													{/if}
													{#if t.rolled_to}
														<span class="rounded bg-sky-500/15 px-1 py-0.5 text-[9px] font-mono text-sky-300 border border-sky-500/30" title={`Weitergerollt zu Trade ${t.rolled_to}`}>
															&rarr; {t.rolled_to}
														</span>
													{/if}
												</div>
											</td>
											<td class="p-2 text-slate-400">{t.entry_date}</td>
											<td class="p-2 text-slate-400">{t.exit_date}</td>
											<td class="p-2 font-bold {t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
												{t.pnl >= 0 ? `+$${Number(t.pnl).toFixed(2)}` : `-$${Math.abs(Number(t.pnl)).toFixed(2)}`}
											</td>
											<td class="p-2 font-semibold {t.return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
												{t.return_pct >= 0 ? `+${Number(t.return_pct).toFixed(1)}%` : `${Number(t.return_pct).toFixed(1)}%`}
											</td>
											<td class="p-2 text-slate-400 font-sans">
												<div class="flex items-center gap-1.5">
													<span>{t.exit_reason}</span>
													{#if t.exit_reason && t.exit_reason.toLowerCase().includes('roll')}
														<RotateCw class="h-3 w-3 text-amber-400 inline shrink-0" />
													{/if}
												</div>
											</td>
										</tr>
										{#if isExpanded && hasLegs}
											<tr class="bg-slate-950/80">
												<td colspan="6" class="px-3 py-2.5 font-sans">
													<div class="rounded-lg border border-slate-800 bg-slate-900/80 p-2.5 space-y-2">
														<div class="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
															<span class="font-bold uppercase tracking-wider text-sky-400">
																Ausgeführte Options-Legs ({t.id})
															</span>
															{#if t.initial_net_premium !== null && t.initial_net_premium !== undefined}
																<span class="font-mono">
																	Initial Net Premium:
																	<strong class="{t.initial_net_premium >= 0 ? 'text-emerald-400' : 'text-amber-300'}">
																		{t.initial_net_premium >= 0 ? `+$${Number(t.initial_net_premium).toFixed(2)}` : `-$${Math.abs(Number(t.initial_net_premium)).toFixed(2)}`}
																	</strong>
																</span>
															{/if}
														</div>
														<div class="overflow-x-auto">
															<table class="w-full text-left font-mono text-[10px]">
																<thead class="text-[9px] uppercase text-slate-500 border-b border-slate-800">
																	<tr>
																		<th class="py-1 pr-2">Aktion</th>
																		<th class="py-1 pr-2">Typ</th>
																		<th class="py-1 pr-2">Strike</th>
																		<th class="py-1 pr-2">Verfall</th>
																		<th class="py-1 pr-2">Anz.</th>
																		<th class="py-1 pr-2">Entry</th>
																		<th class="py-1 pr-2">Exit</th>
																		<th class="py-1 pr-2">Leg PnL</th>
																		<th class="py-1 pr-2">Delta</th>
																		<th class="py-1">IV</th>
																	</tr>
																</thead>
																<tbody class="divide-y divide-slate-800/50 text-slate-300">
																	{#each t.legs as leg}
																		<tr>
																			<td class="py-1 pr-2 font-bold {leg.action === 'SELL' ? 'text-amber-400' : 'text-sky-400'}">
																				{leg.action}
																			</td>
																			<td class="py-1 pr-2">
																				<span class="rounded px-1 py-0.5 text-[9px] font-semibold {leg.option_type === 'P' ? 'bg-rose-500/15 text-rose-300' : leg.option_type === 'UNDERLYING' ? 'bg-sky-500/15 text-sky-300' : 'bg-emerald-500/15 text-emerald-300'}">
																					{leg.option_type === 'P' ? 'PUT' : leg.option_type === 'UNDERLYING' ? 'UNDERLYING' : 'CALL'}
																				</span>
																			</td>
																			<td class="py-1 pr-2 font-semibold text-white">{leg.strike !== null && leg.strike !== undefined ? Number(leg.strike).toFixed(0) : '-'}</td>
																			<td class="py-1 pr-2 text-slate-400">{leg.expire_date ?? '-'}</td>
																			<td class="py-1 pr-2">{leg.contracts}x</td>
																			<td class="py-1 pr-2">${Number(leg.entry_price).toFixed(2)}</td>
																			<td class="py-1 pr-2">
																				{leg.exit_price !== null && leg.exit_price !== undefined ? `$${Number(leg.exit_price).toFixed(2)}` : '-'}
																			</td>
																			<td class="py-1 pr-2 font-semibold {leg.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
																				{leg.pnl >= 0 ? `+$${Number(leg.pnl).toFixed(2)}` : `-$${Math.abs(Number(leg.pnl)).toFixed(2)}`}
																			</td>
																			<td class="py-1 pr-2 text-slate-400">{Number(leg.delta || 0).toFixed(2)}</td>
																			<td class="py-1 text-slate-400">{((Number(leg.implied_volatility || 0)) * 100).toFixed(1)}%</td>
																		</tr>
																	{/each}
																</tbody>
															</table>
														</div>
													</div>
												</td>
											</tr>
										{/if}
									{/each}
									{#if filteredTrades.length === 0}
										<tr>
											<td colspan="6" class="p-5 text-center text-slate-500 italic">
												{#if trades.length === 0}
													Noch keine Trades simuliert. Klicke auf 'Backtest Starten'.
												{:else}
													Keine Trades entsprechen dem Filter.
												{/if}
											</td>
										</tr>
									{/if}
								</tbody>
							</table>
						</div>
					</div>
				</div>
			</div>

			<!-- Sticky Mobile Action Bar (Studio only) -->
			<div class="lg:hidden fixed bottom-0 inset-x-0 z-20 flex items-center justify-between gap-2 border-t border-slate-800 bg-slate-900/95 backdrop-blur px-3.5 py-2.5 shadow-2xl">
				<button
					type="button"
					onclick={() => {
						isChatOpen = true;
						setTimeout(() => {
							document.getElementById('mobile-copilot-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
						}, 50);
					}}
					class="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 transition"
				>
					<Bot class="h-3.5 w-3.5 text-sky-400" />
					<span>Co-Pilot</span>
				</button>

				<button
					type="button"
					onclick={runActiveBacktest}
					disabled={isRunningBacktest}
					class="flex-1 flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-bold text-white shadow-md hover:bg-emerald-500 active:scale-95 disabled:opacity-50 transition"
				>
					{#if isRunningBacktest}
						<RefreshCw class="h-4 w-4 animate-spin" />
						<span>Berechne... ({elapsedSeconds.toFixed(1)}s)</span>
					{:else}
						<Play class="h-4 w-4 fill-white" />
						<span>Backtest Starten</span>
					{/if}
				</button>
			</div>
		{:else if activeTab === 'lab'}
			<!-- Tab 2: Autonomous Research Lab -->
			<div class="w-full flex flex-col space-y-6 max-w-5xl mx-auto pb-16">

				<!-- Lab Hero / Header Banner -->
				<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-4 sm:p-5 shadow-xl">
					<div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3 mb-5">
						<div class="flex items-start sm:items-center gap-3">
							<div class="flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-xl bg-sky-500/10 text-sky-400 border border-sky-500/20 shadow-inner">
								<Sparkles class="h-5 w-5" />
							</div>
							<div class="min-w-0">
								<div class="flex flex-wrap items-center gap-2">
									<h2 class="text-base font-bold text-white tracking-tight">Autonomes Forschungs-Labor</h2>
									<span class="rounded bg-sky-500/10 px-2 py-0.5 text-[10px] font-semibold text-sky-400 border border-sky-500/20 whitespace-nowrap">
										Evolutionäre Mutationen
									</span>
								</div>
								<p class="text-xs text-slate-400 mt-0.5">
									Wähle eine Ausgangsstrategie als Fundament. Der LLM-Agent formuliert ökonomische Hypothesen, mutiert Hebel und validiert jede Generation im Gauntlet-Stresstest.
								</p>
							</div>
						</div>
					</div>

					<!-- STEP 1: Ausgangsbasis / Starting Strategy Selection -->
					<div class="rounded-xl border border-slate-800 bg-slate-950/70 p-3.5 sm:p-4 mb-5">
						<div class="flex flex-wrap items-center justify-between gap-2 mb-3">
							<div class="flex items-center gap-2">
								<Compass class="h-4 w-4 text-sky-400" />
								<span class="text-xs font-bold uppercase tracking-wider text-slate-200">1. Ausgangspunkt / Basis-Strategie festlegen</span>
							</div>

							<!-- Source Segmented Pills -->
							<div class="flex items-center gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800 text-[11px] overflow-x-auto max-w-full">
								<button
									type="button"
									onclick={() => (labBaselineSource = 'studio')}
									class="flex flex-shrink-0 items-center gap-1.5 px-2.5 py-1.5 sm:py-1 rounded-md whitespace-nowrap transition {labBaselineSource === 'studio' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
								>
									<Sliders class="h-3 w-3" />
									<span>Aktuelles Studio</span>
								</button>
								<button
									type="button"
									onclick={() => (labBaselineSource = 'saved')}
									class="flex flex-shrink-0 items-center gap-1.5 px-2.5 py-1.5 sm:py-1 rounded-md whitespace-nowrap transition {labBaselineSource === 'saved' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
								>
									<Bookmark class="h-3 w-3" />
									<span>Gespeicherte ({Object.keys(savedStrategies).length})</span>
								</button>
								<button
									type="button"
									onclick={() => (labBaselineSource = 'preset')}
									class="flex flex-shrink-0 items-center gap-1.5 px-2.5 py-1.5 sm:py-1 rounded-md whitespace-nowrap transition {labBaselineSource === 'preset' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
								>
									<Layers class="h-3 w-3" />
									<span>Standard-Preset</span>
								</button>
								<button
									type="button"
									onclick={() => (labBaselineSource = 'experiment')}
									class="flex flex-shrink-0 items-center gap-1.5 px-2.5 py-1.5 sm:py-1 rounded-md whitespace-nowrap transition {labBaselineSource === 'experiment' ? 'bg-sky-600 text-white font-semibold shadow-sm' : 'text-slate-400 hover:text-white'}"
								>
									<Flame class="h-3 w-3" />
									<span>Aus Leaderboard</span>
								</button>
							</div>
						</div>

						<!-- Specific Source Sub-Selection Controls -->
						{#if labBaselineSource === 'saved'}
							<div class="mb-3 p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2 sm:gap-3">
								<div class="flex flex-col sm:flex-row sm:items-center gap-2 flex-1 min-w-0">
									<label class="text-[11px] font-medium text-slate-300 whitespace-nowrap" for="lab-saved-strategy-select">Strategie wählen:</label>
									{#if Object.keys(savedStrategies).length > 0}
										<select
											id="lab-saved-strategy-select"
											bind:value={labSelectedSavedName}
											class="w-full sm:flex-1 min-w-0 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none"
										>
											{#each Object.keys(savedStrategies) as name}
												<option value={name}>{name}</option>
											{/each}
										</select>
									{:else}
										<span class="text-xs text-amber-400 italic">
											Noch keine Strategien gespeichert. Speichere im Studio eine Strategie mit 'Strategie speichern' oder wähle ein Preset.
										</span>
									{/if}
								</div>
							</div>
						{:else if labBaselineSource === 'preset'}
							<div class="mb-3 p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex flex-wrap items-center gap-2">
								<span class="text-[11px] font-medium text-slate-300">Preset:</span>
								{#each [
									{ id: 'BULL_PUT_SPREAD', label: 'Bull Put Spread' },
									{ id: 'BEAR_CALL_SPREAD', label: 'Bear Call Spread' },
									{ id: 'IRON_CONDOR', label: 'Iron Condor' },
									{ id: 'STRANGLE', label: 'Strangle' },
									{ id: 'NAKED_PUT', label: 'Naked Put' }
								] as p}
									<button
										type="button"
										onclick={() => (labSelectedPreset = p.id as any)}
										class="rounded px-2.5 py-1 text-xs transition {labSelectedPreset === p.id ? 'bg-sky-600 font-semibold text-white shadow-sm' : 'bg-slate-800 text-slate-400 hover:text-white'}"
									>
										{p.label}
									</button>
								{/each}
							</div>
						{:else if labBaselineSource === 'experiment'}
							<div class="mb-3 p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2 sm:gap-3">
								<div class="flex flex-col sm:flex-row sm:items-center gap-2 flex-1 min-w-0">
									<label class="text-[11px] font-medium text-slate-300 whitespace-nowrap" for="lab-experiment-select">Experiment als Ausgangspunkt:</label>
									{#if topExperiments.length > 0}
										<select
											id="lab-experiment-select"
											bind:value={labSelectedExpId}
											class="w-full sm:flex-1 min-w-0 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none font-mono"
										>
											{#each topExperiments as exp}
												<option value={exp.id ?? exp.hypothesis_id}>
													#{exp.run_id ?? exp.id ?? exp.hypothesis_id} [Sharpe {exp.sharpe_ratio?.toFixed(2)} | CAGR {exp.cagr?.toFixed(1)}%] - {exp.hypothesis_text?.slice(0, 60)}...
												</option>
											{/each}
										</select>
									{:else}
										<span class="text-xs text-slate-400 italic">Noch keine Experimente im Leaderboard gefunden.</span>
									{/if}
								</div>
							</div>
						{/if}

						<!-- Selected Baseline Interactive Card -->
						<div class="rounded-lg border border-sky-500/20 bg-sky-950/10 p-3.5">
							<div class="flex flex-wrap items-center justify-between gap-2 mb-3 border-b border-slate-800/80 pb-2.5">
								<div class="flex flex-wrap items-center gap-2 min-w-0">
									<span class="rounded bg-sky-500/20 px-2 py-0.5 text-[10px] font-bold text-sky-400 border border-sky-500/30">
										{effectiveBaseline.sourceLabel}
									</span>
									<span class="rounded bg-indigo-500/15 px-2 py-0.5 font-mono text-[10px] font-bold text-indigo-300 border border-indigo-500/30">
										{effectiveBaseline.symbol || dataSymbol}
									</span>
									<h4 class="text-xs font-bold text-white flex items-center gap-1.5">
										<span>{effectiveBaseline.name}</span>
									</h4>
								</div>
								<div class="flex flex-wrap items-center gap-2">
									{#if labBaselineSource === 'studio'}
										<button
											type="button"
											onclick={() => { labBaselineSource = 'studio'; }}
											title="Aktuelle Studio-Werte synchronisieren"
											class="flex items-center gap-1 rounded bg-slate-800 hover:bg-slate-700 px-2.5 py-1.5 sm:py-1 text-[11px] text-slate-300 transition whitespace-nowrap"
										>
											<RefreshCw class="h-3 w-3 text-sky-400" />
											<span>Sync Studio</span>
										</button>
									{/if}
									<button
										type="button"
										onclick={loadLabBaselineIntoStudio}
										title="Diese Konfiguration ins Studio laden und dort anpassen / testen"
										class="flex items-center gap-1 rounded bg-sky-600/30 hover:bg-sky-600 px-2.5 py-1.5 sm:py-1 text-[11px] font-medium text-sky-300 hover:text-white transition whitespace-nowrap"
									>
										<Sliders class="h-3 w-3" />
										<span>Im Studio ansehen & bearbeiten</span>
									</button>
								</div>
							</div>

							<!-- Baseline Legs & Rules Snapshot -->
							{#if effectiveBaseline.sub_strategies && effectiveBaseline.sub_strategies.length > 1}
								<div class="mb-2.5 flex flex-wrap items-center gap-1.5 rounded-lg border border-purple-500/30 bg-purple-950/20 px-2.5 py-1.5 text-xs">
									<span class="text-[10px] font-bold uppercase tracking-wider text-purple-300">🧩 Sub-Strategien:</span>
									{#each effectiveBaseline.sub_strategies as s}
										<span class="rounded border border-purple-500/40 bg-slate-900 px-2 py-0.5 font-mono text-[11px] text-purple-200">
											{s.name || s.id} ({Math.round((s.allocation_pct ?? 0.5) * 100)}%)
											{#if Array.isArray(s.activation_rules) && s.activation_rules.length > 0}
												<span class="text-amber-300 ml-1">[{s.activation_rules.join(', ')}]</span>
											{/if}
										</span>
									{/each}
								</div>
							{/if}
							<div class="grid grid-cols-1 md:grid-cols-12 gap-3 text-xs">
								<!-- Legs (Col 6) -->
								<div class="md:col-span-6 space-y-1.5">
									<span class="text-[10px] uppercase font-bold text-slate-400 block tracking-wider">Option Legs:</span>
									<div class="flex flex-wrap gap-1.5">
										{#each effectiveBaseline.legs as leg, i}
											<div class="inline-flex items-center gap-1.5 rounded-md border border-slate-700/80 bg-slate-900/90 px-2 py-1 text-[11px] font-mono">
												<span class="font-bold {leg.action === 'SELL' ? 'text-amber-400' : 'text-sky-400'}">
													{leg.action}
												</span>
												<span class="rounded px-1 text-[10px] font-semibold {leg.option_type === 'P' ? 'bg-rose-500/20 text-rose-400' : leg.option_type === 'UNDERLYING' ? 'bg-sky-500/20 text-sky-400' : 'bg-emerald-500/20 text-emerald-400'}">
													{leg.option_type === 'P' ? 'PUT' : leg.option_type === 'UNDERLYING' ? 'UNDERLYING' : 'CALL'}
												</span>
												{#if leg.option_type !== 'UNDERLYING'}
													<span class="text-slate-300">
														{#if i > 0 && leg.mode === 'OFFSET' && leg.strike_offset !== undefined && leg.strike_offset !== null}
															{leg.strike_offset > 0 ? `+${leg.strike_offset}` : leg.strike_offset} pt
														{:else}
															{(leg.target_delta ?? 0.20) * 100}Δ
														{/if}
													</span>
													<span class="text-[10px] text-slate-500">@{leg.target_dte}d</span>
												{/if}
											</div>
										{/each}
									</div>
								</div>

								<!-- Exit & Entry Rules (Col 6) -->
								<div class="md:col-span-6 space-y-1.5">
									<span class="text-[10px] uppercase font-bold text-slate-400 block tracking-wider">Regeln & Filter:</span>
									<div class="flex flex-wrap gap-1.5 text-[11px]">
										<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5 text-slate-300 font-mono">
											TP: <strong class="text-emerald-400">{Math.round((effectiveBaseline.profitTargetPct || 0.5) * 100)}%</strong>
										</span>
										<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5 text-slate-300 font-mono">
											SL: <strong class="text-rose-400">{Math.round((effectiveBaseline.stopLossPct || 2.0) * 100)}%</strong>
										</span>
										<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5 text-slate-300 font-mono">
											DTE Exit: <strong class="text-sky-400">{effectiveBaseline.dteLimit || 21}d</strong>
										</span>
										<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5 text-slate-300 font-mono">
											Tage: {effectiveBaseline.weekdays.map((d: number) => weekdayLabels.find((l) => l.id === d)?.label).filter(Boolean).join(', ')}
										</span>
										<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5 text-slate-300 font-mono">
											Risiko: <strong>{((effectiveBaseline.riskPct || 0.015) * 100).toFixed(1)}%</strong>
										</span>
										{#if effectiveBaseline.customEntryRules && effectiveBaseline.customEntryRules.length > 0}
											<span class="rounded bg-emerald-500/10 border border-emerald-500/20 px-2 py-0.5 text-emerald-400 font-mono">
												{effectiveBaseline.customEntryRules.length} Entry-Filter
											</span>
										{/if}
										{#if effectiveBaseline.customExitRules && effectiveBaseline.customExitRules.length > 0}
											<span class="rounded bg-rose-500/10 border border-rose-500/20 px-2 py-0.5 text-rose-400 font-mono">
												{effectiveBaseline.customExitRules.length} Exit-Filter
											</span>
										{/if}
									</div>
								</div>
							</div>
						</div>
					</div>

					<!-- STEP 2: Forschungs-Ziel & Hypothesen-Fokus -->
					<div class="space-y-4">
						<div class="flex items-center gap-2">
							<Target class="h-4 w-4 text-sky-400" />
							<span class="text-xs font-bold uppercase tracking-wider text-slate-200">2. Forschungs-Ziel & Mutations-Fokus definieren</span>
						</div>

						<!-- Quick Goal Presets -->
						<div>
							<span class="block text-[11px] font-medium text-slate-400 mb-1.5">Ziel-Vorlagen zur schnellen Auswahl:</span>
							<div class="flex flex-wrap gap-1.5">
								{#each researchGoalPresets as preset}
									<button
										type="button"
										onclick={() => applyGoalPreset(preset.prompt)}
										class="rounded-lg border border-slate-700/80 bg-slate-950/80 hover:bg-slate-800 px-2.5 py-1 text-xs text-slate-300 hover:text-white transition shadow-sm {researchGoal === preset.prompt ? 'border-sky-500 text-sky-300 bg-sky-950/30 font-semibold' : ''}"
									>
										{preset.label}
									</button>
								{/each}
							</div>
						</div>

						<!-- Goal Input Field -->
						<div>
							<label class="block text-xs font-medium text-slate-300" for="research-goal-input">
								Forschungs-Auftrag / Hypothesen-Fokus (an den Gemini-Agenten):
							</label>
							<textarea
								id="research-goal-input"
								bind:value={researchGoal}
								rows="2"
								placeholder="z.B. Optimiere SPX Put Spreads für Sharpe > 1.3 und MaxDD < 10% unter Berücksichtigung von VIX-Regimen."
								class="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none resize-none font-sans"
							></textarea>
						</div>

						<!-- Exploration Focus Areas (Checkboxes/Pills) -->
						<div>
							<span class="block text-[11px] font-medium text-slate-400 mb-1.5">
								Erlaubte Mutations-Hebel (vom Agenten zu explorieren):
							</span>
							<div class="flex flex-wrap gap-2">
								{#each [
									{ id: 'deltas', label: '🎯 Deltas & Flügelweiten' },
									{ id: 'dte', label: '⏱️ Laufzeiten & DTE' },
									{ id: 'exit_rules', label: '💰 Profit- & Stop-Loss-Ziele' },
									{ id: 'filters', label: '📊 Marktfilter (VIX, Trend, ATR)' },
									{ id: 'sizing', label: '⚖️ Positionsgröße & Margin' },
									{ id: 'composite', label: '🧩 Sub-Strategien & Regime-Allokation' }
								] as area}
									<button
										type="button"
										onclick={() => toggleFocusArea(area.id)}
										class="rounded-lg px-2.5 py-1 text-xs font-medium transition border {labFocusAreas.includes(area.id) ? 'bg-sky-600/20 border-sky-500/50 text-sky-300 font-semibold shadow-sm' : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-300'}"
									>
										{area.label}
									</button>
								{/each}
							</div>
						</div>

						<!-- Controls Row: Max Iterations, Baseline Benchmark Toggle, Start/Stop Button -->
						<div class="grid grid-cols-1 sm:grid-cols-12 gap-3 items-end pt-2 border-t border-slate-800/80">
							<div class="sm:col-span-3">
								<label class="block text-[11px] font-medium text-slate-400" for="max-iterations-input">
									Max Generationen
								</label>
								<input
									id="max-iterations-input"
									type="number"
									min="1"
									max="10"
									bind:value={maxIterations}
									class="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
								/>
							</div>

							<div class="sm:col-span-5 flex items-center h-full py-1 sm:py-0 sm:pb-2">
								<label class="flex items-center gap-2 text-xs text-slate-300 cursor-pointer select-none" for="baseline-checkbox">
									<input
										id="baseline-checkbox"
										type="checkbox"
										bind:checked={labIncludeBaseline}
										class="h-4 w-4 rounded border-slate-700 bg-slate-950 text-sky-600 focus:ring-sky-500"
									/>
									<span>Ausgangsbasis als Benchmark mit-testen (Gen 0)</span>
								</label>
							</div>

							<div class="sm:col-span-4 flex items-center gap-2">
								{#if isSweeping}
									<button
										type="button"
										onclick={stopSweep}
										class="w-full rounded-lg bg-rose-600 px-3 py-2 text-xs font-semibold text-white hover:bg-rose-500 transition shadow"
									>
										Forschung Abbrechen
									</button>
								{:else}
									<button
										type="button"
										onclick={startSweepWebSocket}
										class="w-full flex items-center justify-center gap-2 rounded-lg bg-sky-600 px-3 py-2 text-xs font-semibold text-white hover:bg-sky-500 transition shadow"
									>
										<Sparkles class="h-3.5 w-3.5" />
										<span>Forschung Starten</span>
									</button>
								{/if}
							</div>
						</div>
					</div>

					<!-- Live Background Run Progress Bar & Status -->
					<div class="mt-4 rounded-lg bg-slate-950 p-3 border border-slate-800">
						<div class="flex flex-wrap items-center justify-between gap-2 text-xs mb-1.5">
							<div class="flex items-center gap-2">
								<span class="font-medium text-slate-400">Live Status:</span>
								{#if isSweeping}
									<span class="rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
										Hintergrund-Job aktiv
									</span>
								{:else if sweepRunStatus !== 'IDLE'}
									<span class="rounded bg-slate-800 border border-slate-700 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300">
										Letzter Run: {sweepRunStatus}
									</span>
								{/if}
								{#if sweepSessionId}
									<span class="text-[10px] font-mono text-slate-500">{sweepSessionId}</span>
								{/if}
							</div>
							<span class="text-sky-400 font-mono text-[11px]">{sweepStatus}</span>
						</div>
						<div class="h-1.5 w-full bg-slate-800 rounded-full overflow-hidden">
							<div class="h-full transition-all duration-300 {isSweeping ? 'bg-sky-500 w-2/3 animate-pulse' : sweepRunStatus === 'ERROR' || sweepRunStatus === 'INTERRUPTED' ? 'bg-rose-500 w-full' : sweepRunStatus === 'CANCELLED' ? 'bg-amber-500 w-full' : 'bg-sky-500 w-full'}"></div>
						</div>
						{#if sweepGoalPrompt && sweepRunStatus !== 'IDLE'}
							<p class="mt-2 text-[11px] text-slate-400 truncate" title={sweepGoalPrompt}>
								<span class="text-slate-500">Ziel:</span> {sweepGoalPrompt}
							</p>
						{/if}

						{#if sweepLogs.length > 0}
							<div class="mt-2.5 pt-2 border-t border-slate-900 flex items-center justify-between">
								<button
									type="button"
									onclick={() => (showSweepLogs = !showSweepLogs)}
									class="text-[11px] text-slate-400 hover:text-slate-200 flex items-center gap-1"
								>
									<Terminal class="h-3 w-3" />
									<span>{showSweepLogs ? 'Forschungs-Logs verbergen' : `Forschungs-Logs anzeigen (${sweepLogs.length})`}</span>
								</button>
								<span class="text-[10px] text-slate-500 font-mono">{isSweeping ? 'Live Sync' : 'Abgeschlossen'}</span>
							</div>

							{#if showSweepLogs}
								<div class="mt-2 max-h-40 overflow-y-auto rounded bg-slate-900 p-2 font-mono text-[10px] text-slate-300 space-y-1">
									{#each sweepLogs as log}
										<div class="flex items-start gap-1.5">
											<span class="text-sky-400">[{log.status}]</span>
											<span class="text-slate-200">{log.hypothesis || log.step || JSON.stringify(log)}</span>
										</div>
									{/each}
								</div>
							{/if}
						{/if}
					</div>
				</div>

				<!-- STEP 3: Research Results & Lineage -->
				<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl">
					<div class="flex items-center justify-between mb-4 border-b border-slate-800 pb-3">
						<h3 class="text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2">
							<GitBranch class="h-4 w-4 text-emerald-400" />
							3. Forschungs-Ergebnisse & Mutations-Stammbaum
						</h3>
						{#if sweepResults.length > 0}
							<span class="text-xs font-mono text-slate-400">
								{#if isSweeping}
									Zwischenstand: {sweepResults.length} Generation(en)
								{:else}
									{sweepResults.length} Generation(en)
								{/if}
							</span>
						{/if}
					</div>

					<div class="space-y-4">
						{#if sweepResults.some(r => r.session_review)}
							{@const review = sweepResults.find(r => r.session_review)?.session_review}
							{#if review}
								<div class="rounded-xl border border-indigo-500/40 bg-gradient-to-r from-indigo-950/40 to-purple-950/30 p-4 transition shadow-lg">
									<div class="flex items-center justify-between mb-2">
										<div class="flex items-center gap-2">
											<span class="rounded bg-indigo-500/30 px-2.5 py-0.5 text-[10px] font-bold text-indigo-300 border border-indigo-400/30">
												Phase 4 • Agent Session Review & Handover
											</span>
											{#if review.heuristic_overridden}
												<span class="rounded bg-amber-500/30 px-2 py-0.5 text-[10px] font-bold text-amber-300 border border-amber-400/30">
													Heuristik überstimmt (Veto)
												</span>
											{:else}
												<span class="rounded bg-emerald-500/30 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-400/30">
													Heuristik bestätigt
												</span>
											{/if}
										</div>
										<span class="text-xs text-indigo-300 font-mono">Bester Run: #{review.verified_best_run_id}</span>
									</div>
									<div class="text-xs text-slate-200 mb-2 leading-relaxed">
										<span class="font-semibold text-indigo-300">Begründung:</span> {review.best_run_rationale}
									</div>
									{#if review.iteration_budget_exhaustion_analysis}
										<div class="text-xs text-slate-300 mb-2 leading-relaxed bg-slate-900/60 p-2.5 rounded-lg border border-slate-800">
											<span class="font-semibold text-amber-300">Budget- & Grenzen-Analyse:</span> {review.iteration_budget_exhaustion_analysis}
										</div>
									{/if}
									{#if review.untested_blindspots && review.untested_blindspots.length > 0}
										<div class="text-[11px] text-slate-400 mb-1">
											<span class="font-semibold text-slate-300">Ungetestete Blindspots:</span> {review.untested_blindspots.join(', ')}
										</div>
									{/if}
									{#if review.next_recommended_hypotheses && review.next_recommended_hypotheses.length > 0}
										<div class="text-[11px] text-slate-400">
											<span class="font-semibold text-slate-300">Empfohlene nächste Hypothesen:</span> {review.next_recommended_hypotheses.join(', ')}
										</div>
									{/if}
								</div>
							{/if}
						{/if}

						{#each sweepResults as r}
							{#if r.is_baseline}
								<!-- Gen 0 Baseline Benchmark Card -->
								<div class="rounded-xl border border-sky-500/40 bg-sky-950/20 p-4 transition shadow-md">
									<div class="flex items-center justify-between mb-2">
										<div class="flex flex-wrap items-center gap-2">
											<span class="rounded bg-sky-500/30 px-2.5 py-0.5 text-[10px] font-bold text-sky-300 border border-sky-400/30">
												Gen 0 • Ausgangs-Referenz
											</span>
											{#if r.run_id}
												<span class="rounded bg-slate-900/90 px-2 py-0.5 font-mono text-[10px] font-bold text-sky-300 border border-sky-500/30" title="Globale Run-ID">
													Run #{r.run_id}
												</span>
											{/if}
											<h4 class="text-xs font-bold text-white">{r.hypothesis}</h4>
										</div>
										<div class="flex items-center gap-2">
											{#if r.is_best_in_session}
												<span class="inline-flex items-center gap-1 rounded bg-amber-500/20 px-2.5 py-0.5 text-[10px] font-bold text-amber-400 border border-amber-500/30">
													<Trophy class="h-3 w-3" />
													<span>Bester Run</span>
												</span>
											{/if}
											<button
												type="button"
												onclick={() => loadExperimentIntoStudio({ hypothesis_text: r.hypothesis, config: r.config, policy_code: r.policy_code })}
												class="rounded bg-sky-600/30 hover:bg-sky-600 px-2.5 py-1 text-[11px] text-sky-300 hover:text-white transition font-medium"
											>
												Im Studio öffnen
											</button>
											<button
												type="button"
												onclick={() => viewInLeaderboard('lab')}
												title="Im Leaderboard anzeigen"
												class="rounded bg-purple-600/30 hover:bg-purple-600 px-2.5 py-1 text-[11px] text-purple-300 hover:text-white transition font-medium flex items-center gap-1"
											>
												<BarChart3 class="h-3 w-3" />
												<span>Leaderboard</span>
											</button>
										</div>
									</div>

									<p class="text-[11px] text-slate-400 italic mb-3">"{r.rationale}"</p>

									{#if r.error}
										<div class="mb-3 flex items-center gap-2 rounded-lg border border-rose-800/80 bg-rose-950/60 p-2 text-[11px] text-rose-300">
											<span class="font-bold text-rose-400">Hinweis / Fehler:</span>
											<span>{r.error}</span>
										</div>
									{/if}

									<div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center text-xs border-t border-sky-900/40 pt-2 font-mono">
										<div class="rounded bg-slate-950/60 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-400 block font-sans">Sharpe (Basis)</span>
											<span class="font-bold text-sky-400 text-sm">{r.sharpe_ratio?.toFixed(2)}</span>
										</div>
										<div class="rounded bg-slate-950/60 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-400 block font-sans">CAGR</span>
											<span class="font-bold text-emerald-400 text-sm">{r.cagr?.toFixed(1)}%</span>
										</div>
										<div class="rounded bg-slate-950/60 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-400 block font-sans">Max Drawdown</span>
											<span class="font-bold text-rose-400 text-sm">{r.max_drawdown_pct?.toFixed(1)}%</span>
										</div>
										<div class="rounded bg-slate-950/60 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-400 block font-sans">Win Rate</span>
											<span class="font-bold text-amber-400 text-sm">{((r.win_rate !== undefined && r.win_rate !== null ? (r.win_rate > 1 ? r.win_rate : r.win_rate * 100) : 0)).toFixed(0)}%</span>
										</div>
									</div>
								</div>
							{:else}
								{@const parentRunLabel = getParentRunLabel(r.parent_run_id)}
								{@const displayMutations = getDisplayMutations(r)}
								<!-- Mutations Gen 1..N Card -->
								<div class="rounded-xl border border-slate-800 bg-slate-950/80 p-4 transition hover:border-slate-700">
									<div class="flex flex-wrap items-center justify-between gap-2 mb-2">
										<div class="flex flex-wrap items-center gap-2">
											<span class="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-400 border border-emerald-500/30">
												Gen {r.iteration}
											</span>
											{#if r.run_id}
												<span class="rounded bg-slate-900/90 px-2 py-0.5 font-mono text-[10px] font-bold text-slate-200 border border-slate-700" title="Globale Run-ID">
													Run #{r.run_id}
												</span>
											{/if}
											{#if parentRunLabel}
												<span class="rounded bg-indigo-950/70 px-2 py-0.5 font-mono text-[10px] text-indigo-300 border border-indigo-500/30" title="Übergeordneter Ausgangs-Run dieser Mutation">
													&crarr; von {parentRunLabel}
												</span>
											{/if}
											{#if r.deduplicated_from_run_id}
												<span class="rounded bg-amber-950/70 px-2 py-0.5 font-mono text-[10px] text-amber-300 border border-amber-500/30" title="Konfiguration identisch mit bestehendem Run">
													Duplikat von Run #{r.deduplicated_from_run_id}
												</span>
											{/if}
											<h4 class="text-xs font-semibold text-white">{r.hypothesis}</h4>
										</div>

										<div class="flex items-center gap-2">
											{#if r.is_best_in_session}
												<span class="inline-flex items-center gap-1 rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-bold text-amber-400 border border-amber-500/30">
													<Trophy class="h-3 w-3" />
													<span>Bester Run</span>
												</span>
											{/if}
											<span class="rounded px-2 py-0.5 text-[10px] font-bold {r.verdict === 'PROMISING' ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30' : 'bg-slate-800 text-slate-400 border border-slate-700'}">
												{r.verdict}
											</span>
											<button
												type="button"
												onclick={() => loadExperimentIntoStudio({ hypothesis_text: r.hypothesis, config: r.config, policy_code: r.policy_code })}
												class="rounded bg-sky-600/30 px-2 py-1 text-[11px] text-sky-400 hover:bg-sky-600 hover:text-white transition font-medium"
											>
												Im Studio öffnen
											</button>
											<button
												type="button"
												onclick={() => setMutationAsBaseline(r)}
												title="Diese Mutation als neuen Ausgangspunkt im Labor festlegen"
												class="rounded bg-emerald-600/30 px-2 py-1 text-[11px] text-emerald-400 hover:bg-emerald-600 hover:text-white transition font-medium flex items-center gap-1"
											>
												<Compass class="h-3 w-3" />
												<span>Als Basis</span>
											</button>
											<button
												type="button"
												onclick={() => viewInLeaderboard('lab')}
												title="Im Leaderboard anzeigen"
												class="rounded bg-purple-600/30 hover:bg-purple-600 px-2 py-1 text-[11px] text-purple-300 hover:text-white transition font-medium flex items-center gap-1"
											>
												<BarChart3 class="h-3 w-3" />
												<span>Leaderboard</span>
											</button>
											{#if r.run_id && !r.is_best_in_session}
												<button
													type="button"
													onclick={() => markRunAsBest(r.run_id)}
													title="Diesen Run als Session-Besten markieren"
													class="rounded bg-amber-600/20 hover:bg-amber-600 px-2 py-1 text-[11px] text-amber-300 hover:text-white transition font-medium flex items-center gap-1"
												>
													<Trophy class="h-3 w-3" />
													<span>Als Bester</span>
												</button>
											{/if}
											<button
												type="button"
												onclick={() => openSaveModalForConfig(r.config, `Labor Gen ${r.iteration} - ${r.hypothesis.slice(0, 30)}`)}
												title="Diese Strategie abspeichern"
												class="rounded bg-slate-800 hover:bg-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:text-white transition"
											>
												<Save class="h-3 w-3" />
											</button>
										</div>
									</div>

									<p class="text-[11px] text-slate-400 italic mb-3">"{r.rationale}"</p>

									{#if r.error}
										<div class="mb-3 flex items-center gap-2 rounded-lg border border-rose-800/80 bg-rose-950/60 p-2 text-[11px] text-rose-300">
											<span class="font-bold text-rose-400">Hinweis / Fehler:</span>
											<span>{r.error}</span>
										</div>
									{/if}

									<!-- Mutated Parameters Pill Tags & Pretty-Printed JSON (Minimal Diff vs Parent Run) -->
									{#if displayMutations.length > 0}
										<div class="mb-3 bg-slate-900/60 p-2.5 rounded-lg border border-slate-800/80 space-y-2">
											<span class="block text-[10px] text-slate-500 font-semibold uppercase tracking-wider">
												Mutationen{parentRunLabel ? ` (Delta zu ${parentRunLabel})` : ''}:
											</span>
											<div class="flex flex-wrap items-start gap-1.5">
												{#each displayMutations as diff}
													{@const formatted = formatMutationValue(diff.newVal)}
													{#if diff.removed}
														<span class="rounded bg-rose-950/60 border border-rose-800/60 px-2 py-0.5 text-[10px] font-mono text-rose-300">
															<strong>{diff.path}:</strong> <span class="line-through text-rose-400/80">{formatMutationValue(diff.oldVal).text}</span> &rarr; (entfernt)
														</span>
													{:else if formatted.isJson}
														<div class="w-full rounded bg-sky-950/60 border border-sky-800/60 p-2 text-[10px] font-mono text-sky-300">
															<strong class="block mb-1 text-sky-200">{diff.path}:</strong>
															<pre class="max-h-64 overflow-auto rounded bg-slate-950/90 p-2 text-[10px] leading-relaxed font-mono text-sky-200 border border-sky-900/50 whitespace-pre-wrap break-words">{formatted.text}</pre>
														</div>
													{:else}
														<span class="rounded bg-sky-950/80 border border-sky-800/60 px-2 py-0.5 text-[10px] font-mono text-sky-300">
															<strong>{diff.path}:</strong>
															{#if diff.oldVal !== undefined && !isPlainObject(diff.oldVal) && !Array.isArray(diff.oldVal)}
																<span class="text-slate-400">{String(diff.oldVal)} &rarr;</span>
															{/if}
															<span class="text-sky-200 font-semibold">{formatted.text}</span>
														</span>
													{/if}
												{/each}
											</div>
										</div>
									{/if}

									{#if r.sub_strategy_metrics && Object.keys(r.sub_strategy_metrics).length > 1}
										<div class="flex flex-wrap items-center gap-1.5 mb-3 bg-purple-950/20 p-2 rounded-lg border border-purple-500/30">
											<span class="text-[10px] text-purple-300 font-semibold uppercase tracking-wider">🧩 Sub-Strategien:</span>
											{#each Object.entries(r.sub_strategy_metrics) as [sid, smRaw]}
												{@const sm = smRaw as any}
												<span class="rounded bg-slate-900/90 border border-purple-500/30 px-2 py-0.5 text-[10px] font-mono text-slate-200">
													<strong class="text-purple-300">{sm.name || sid}</strong> ({Math.round((sm.allocation_pct ?? 0.5) * 100)}%): {sm.total_trades ?? 0}T · WR {Number(sm.win_rate_pct ?? 0).toFixed(0)}% · <span class="{(sm.total_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{(sm.total_pnl ?? 0) >= 0 ? '+' : ''}${Number(sm.total_pnl ?? 0).toFixed(0)}</span>
												</span>
											{/each}
										</div>
									{/if}

									<!-- Metrics & Deltas vs Baseline Grid -->
									<div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-center text-xs border-t border-slate-800/80 pt-2 font-mono">
										<div class="rounded bg-slate-900/50 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-500 block font-sans">Sharpe</span>
											<span class="font-bold text-sky-400">{r.sharpe_ratio?.toFixed(2)}</span>
											{#if r.delta_vs_baseline && r.delta_vs_baseline.sharpe !== null}
												<span class="text-[10px] block {r.delta_vs_baseline.sharpe >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{r.delta_vs_baseline.sharpe >= 0 ? '+' : ''}{r.delta_vs_baseline.sharpe.toFixed(2)} vs Basis
												</span>
											{/if}
										</div>
										<div class="rounded bg-slate-900/50 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-500 block font-sans">CAGR</span>
											<span class="font-bold text-emerald-400">{r.cagr?.toFixed(1)}%</span>
											{#if r.delta_vs_baseline && r.delta_vs_baseline.cagr !== null}
												<span class="text-[10px] block {r.delta_vs_baseline.cagr >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{r.delta_vs_baseline.cagr >= 0 ? '+' : ''}{r.delta_vs_baseline.cagr.toFixed(1)}% vs Basis
												</span>
											{/if}
										</div>
										<div class="rounded bg-slate-900/50 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-500 block font-sans">MaxDD</span>
											<span class="font-bold text-rose-400">{r.max_drawdown_pct?.toFixed(1)}%</span>
											{#if r.delta_vs_baseline && r.delta_vs_baseline.max_dd !== null}
												<span class="text-[10px] block {r.delta_vs_baseline.max_dd <= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{r.delta_vs_baseline.max_dd > 0 ? '+' : ''}{r.delta_vs_baseline.max_dd.toFixed(1)}% vs Basis
												</span>
											{/if}
										</div>
										<div class="rounded bg-slate-900/50 p-1.5 border border-slate-800/50">
											<span class="text-[10px] text-slate-500 block font-sans">Win Rate</span>
											<span class="font-bold text-amber-400">{((r.win_rate !== undefined && r.win_rate !== null ? (r.win_rate > 1 ? r.win_rate : r.win_rate * 100) : 0)).toFixed(0)}%</span>
											{#if r.delta_vs_baseline && r.delta_vs_baseline.win_rate !== null}
												<span class="text-[10px] block {r.delta_vs_baseline.win_rate >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
													{r.delta_vs_baseline.win_rate >= 0 ? '+' : ''}{(r.delta_vs_baseline.win_rate * (Math.abs(r.delta_vs_baseline.win_rate) > 1 ? 1 : 100)).toFixed(0)}% vs Basis
												</span>
											{/if}
										</div>
									</div>

									<!-- Per-Iteration Shock Stress-Tests -->
									{#if r.shock_results && r.shock_results.length > 0}
										<div class="mt-2.5 flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-800/80 bg-slate-900/50 p-2">
											<span class="text-[10px] font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1 mr-1">
												<Flame class="h-3 w-3" />
												Stress-Tests:
											</span>
											{#each r.shock_results as sr}
												<span class="inline-flex items-center gap-1.5 rounded border border-slate-700/80 bg-slate-950 px-2 py-0.5 text-[10px] font-mono">
													<span class="text-slate-300 font-sans font-medium">{sr.shock_name}</span>
													<span class="{sr.return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">
														{sr.return_pct >= 0 ? '+' : ''}{Number(sr.return_pct ?? 0).toFixed(1)}%
													</span>
													<span class="text-rose-400/90">DD {Number(sr.max_drawdown_pct ?? 0).toFixed(1)}%</span>
													<span class="text-slate-500">({sr.trades_count ?? 0}T)</span>
												</span>
											{/each}
										</div>
									{/if}

									<!-- Per-Iteration AI Critique -->
									{#if r.critique}
										<div class="mt-2.5 rounded-lg border border-purple-500/20 bg-purple-950/10 p-2.5 text-[11px] space-y-1.5">
											<div class="flex flex-wrap items-center justify-between gap-2">
												<span class="text-[10px] font-bold uppercase tracking-wider text-purple-300 flex items-center gap-1">
													<Sparkles class="h-3 w-3 text-purple-400" />
													Agent Critique
												</span>
												<span class="rounded px-2 py-0.5 text-[10px] font-semibold {r.critique.supports_hypothesis ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30' : 'bg-rose-500/15 text-rose-300 border border-rose-500/30'}">
													{r.critique.supports_hypothesis ? '✓ Stützt Hypothese' : '✗ Hypothese verfehlt'}
												</span>
											</div>
											{#if r.critique.verdict}
												<p class="text-slate-200 font-medium">{r.critique.verdict}</p>
											{/if}
											{#if r.critique.strengths?.length > 0 || r.critique.weaknesses?.length > 0}
												<div class="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-0.5">
													{#if r.critique.strengths?.length > 0}
														<div class="space-y-0.5">
															<span class="text-[10px] font-semibold text-emerald-400 uppercase">Stärken</span>
															<ul class="list-disc list-inside text-[10px] text-slate-300 space-y-0.5">
																{#each r.critique.strengths as s}
																	<li>{s}</li>
																{/each}
															</ul>
														</div>
													{/if}
													{#if r.critique.weaknesses?.length > 0}
														<div class="space-y-0.5">
															<span class="text-[10px] font-semibold text-amber-400 uppercase">Schwächen</span>
															<ul class="list-disc list-inside text-[10px] text-slate-300 space-y-0.5">
																{#each r.critique.weaknesses as w}
																	<li>{w}</li>
																{/each}
															</ul>
														</div>
													{/if}
												</div>
											{/if}
											{#if r.critique.loss_clusters_analysis}
												<p class="text-[10px] text-slate-400"><strong class="text-slate-300">Verlustcluster:</strong> {r.critique.loss_clusters_analysis}</p>
											{/if}
											{#if r.critique.failure_reason}
												<p class="text-[10px] text-rose-300"><strong class="text-rose-400">Scheitergrund:</strong> {r.critique.failure_reason}</p>
											{/if}
											{#if r.critique.untested_blindspots}
												<p class="text-[10px] text-amber-200/90"><strong class="text-amber-400">Blindspots:</strong> {r.critique.untested_blindspots}</p>
											{/if}
										</div>
									{/if}
								</div>
							{/if}
						{/each}

						{#if sweepResults.length === 0}
							<div class="py-12 text-center text-slate-500 italic text-xs">
								Noch kein Forschungs-Run gestartet. Wähle eine Ausgangsbasis, formuliere ein Ziel und klicke auf 'Forschung Starten'.
							</div>
						{/if}
					</div>
				</div>

				<!-- STEP 4: Weiter forschen & Labor-Chat (Post-Run / Live Session Discussion) -->
				{#if sweepSessionId && (sweepResults.length > 0 || labChatMessages.length > 0)}
					<div class="rounded-xl border border-slate-800 bg-slate-900/90 p-4 sm:p-5 shadow-xl space-y-5">
						<!-- Continue Research Controls -->
						<div class="rounded-xl border border-emerald-500/30 bg-gradient-to-r from-emerald-950/30 via-slate-950/80 to-sky-950/30 p-3.5 sm:p-4">
							<div class="flex flex-wrap items-center justify-between gap-2 mb-3">
								<div class="flex items-center gap-2">
									<div class="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
										<RefreshCw class="h-4 w-4 {isSweeping ? 'animate-spin' : ''}" />
									</div>
									<div>
										<h3 class="text-xs font-bold uppercase tracking-wider text-white flex items-center gap-2">
											<span>4. Weiter forschen (Session nahtlos fortsetzen)</span>
											<span class="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-mono text-emerald-300 border border-emerald-500/30">
												{sweepSessionId}
											</span>
										</h3>
										<p class="text-[11px] text-slate-400">
											Setzt direkt auf den bisherigen {sweepResults.length} Läufen dieser Session auf (ohne neue Baseline, inkl. Deduplizierung & Stammbaum).
										</p>
									</div>
								</div>

								<!-- Iteration Budget Selector for Continue -->
								<div class="flex items-center gap-1.5 bg-slate-950/90 px-2.5 py-1.5 rounded-lg border border-slate-800">
									<span class="text-[11px] text-slate-400 font-medium mr-1">Zusätzliche Runs:</span>
									{#each [1, 3, 5, 8] as count}
										<button
											type="button"
											disabled={isSweeping}
											onclick={() => (labContinueIterations = count)}
											class="rounded px-2 py-0.5 text-xs font-mono font-bold transition {labContinueIterations === count ? 'bg-emerald-600 text-white shadow-sm' : 'bg-slate-900 text-slate-400 hover:text-white'} disabled:opacity-50"
										>
											+{count}
										</button>
									{/each}
								</div>
							</div>

							{#if sweepResults.some(r => r.session_review?.next_recommended_hypotheses?.length)}
								{@const nextHypos = sweepResults.find(r => r.session_review)?.session_review?.next_recommended_hypotheses || []}
								{#if nextHypos.length > 0}
									<div class="mb-2.5 flex flex-wrap items-center gap-1.5">
										<span class="text-[10px] font-semibold uppercase tracking-wider text-indigo-300">Review-Vorschläge:</span>
										{#each nextHypos as nh}
											<button
												type="button"
												disabled={isSweeping}
												onclick={() => (labContinueFocus = nh)}
												class="rounded-md border border-indigo-500/30 bg-indigo-950/40 hover:bg-indigo-900/60 px-2 py-0.5 text-[10px] text-indigo-200 transition text-left truncate max-w-md"
												title={nh}
											>
												+ {nh}
											</button>
										{/each}
									</div>
								{/if}
							{/if}

							<div class="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
								<input
									type="text"
									bind:value={labContinueFocus}
									disabled={isSweeping}
									placeholder="Optionaler Fokus für die nächsten Runs (z. B. 'Teste engere Profit Targets bei 45 DTE' oder leer lassen)..."
									onkeydown={(e) => {
										if (e.key === 'Enter' && !isSweeping) continueSweep();
									}}
									class="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-emerald-500 focus:outline-none disabled:opacity-50"
								/>
								<button
									type="button"
									disabled={isSweeping}
									onclick={() => continueSweep()}
									class="flex items-center justify-center gap-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-4 py-2 text-xs font-bold text-white shadow-lg shadow-emerald-950/50 transition whitespace-nowrap"
								>
									<Play class="h-3.5 w-3.5" />
									<span>Weiter forschen (+{labContinueIterations} Runs)</span>
								</button>
							</div>
						</div>

						<!-- Interactive Lab Session Chat -->
						<div class="rounded-xl border border-slate-800 bg-slate-950/80 overflow-hidden">
							<div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/70 px-4 py-3">
								<div class="flex items-center gap-2">
									<Bot class="h-4 w-4 text-sky-400" />
									<span class="text-xs font-bold uppercase tracking-wider text-slate-200">
										Labor-Chat • Diskussion über Ergebnisse & nächste Hypothesen
									</span>
								</div>
								<span class="text-[10px] font-mono text-slate-400">
									Zugriff auf alle {sweepResults.length} Generationen, Stresstests & Knowledge Base
								</span>
							</div>

							<!-- Quick Questions Bar when chat is empty -->
							{#if labChatMessages.length === 0}
								<div class="p-3.5 border-b border-slate-900 bg-slate-950/60">
									<p class="text-[11px] text-slate-400 mb-2">
										Besprich die Ergebnisse dieser Session direkt mit dem Agenten oder lass dir den nächsten Forschungsschritt empfehlen:
									</p>
									<div class="flex flex-wrap gap-1.5">
										{#each [
											'Warum hat der beste Run besser abgeschnitten als die anderen Generationen?',
											'Wo lagen die größten Schwachstellen in den Gauntlet-Stresstests?',
											'Welche Knowledge-Base-Einträge und offenen Fragen passen zu diesen Ergebnissen?',
											'Was sollten wir in den nächsten +3 Runs konkret testen?'
										] as q}
											<button
												type="button"
												disabled={isLabChatLoading}
												onclick={() => sendLabChatMessage(q)}
												class="rounded-lg border border-slate-800 bg-slate-900/90 hover:border-sky-500/40 hover:bg-slate-800 px-2.5 py-1.5 text-[11px] text-slate-300 hover:text-white transition text-left"
											>
												{q}
											</button>
										{/each}
									</div>
								</div>
							{/if}

							<!-- Chat Messages Scroll Area -->
							<div
								bind:this={labChatScrollArea}
								class="max-h-96 overflow-y-auto p-4 space-y-3"
							>
								{#each labChatMessages as msg}
									<div class="flex flex-col {msg.role === 'user' ? 'items-end' : 'items-start'}">
										<div
											class="max-w-[90%] sm:max-w-[82%] rounded-xl px-3.5 py-2.5 text-xs leading-relaxed {msg.role === 'user'
												? 'bg-sky-600 text-white'
												: 'border border-slate-800 bg-slate-900/90 text-slate-200'}"
										>
											<div class="whitespace-pre-wrap break-words">{msg.text}</div>

											{#if msg.role === 'assistant' && msg.suggested_follow_up}
												<div class="mt-3 pt-2.5 border-t border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-2 bg-emerald-950/30 -mx-2 -mb-1 p-2.5 rounded-lg border border-emerald-500/20">
													<div class="text-[11px] text-emerald-200 min-w-0">
														<span class="font-bold text-emerald-400 uppercase text-[10px] block">Empfohlener Fokus für Weiterforschen:</span>
														<span class="italic">{msg.suggested_follow_up}</span>
													</div>
													<div class="flex items-center gap-1.5 flex-shrink-0">
														<button
															type="button"
															onclick={() => (labContinueFocus = msg.suggested_follow_up || '')}
															class="rounded bg-slate-800 hover:bg-slate-700 px-2.5 py-1 text-[10px] font-semibold text-emerald-300 border border-emerald-500/30 transition whitespace-nowrap"
														>
															In Fokus übernehmen
														</button>
														<button
															type="button"
															disabled={isSweeping}
															onclick={() => continueSweep(msg.suggested_follow_up || '')}
															class="rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-2.5 py-1 text-[10px] font-bold text-white transition whitespace-nowrap flex items-center gap-1"
														>
															<Play class="h-2.5 w-2.5" />
															<span>Direkt +{labContinueIterations} Runs</span>
														</button>
													</div>
												</div>
											{/if}
										</div>
									</div>
								{/each}

								{#if isLabChatLoading}
									<div class="flex items-center gap-2 text-xs text-sky-400 font-mono py-1">
										<RefreshCw class="h-3.5 w-3.5 animate-spin" />
										<span>Agent analysiert Session-Ergebnisse & Knowledge Base...</span>
									</div>
								{/if}
							</div>

							<!-- Chat Input Box -->
							<div class="border-t border-slate-800 bg-slate-900/60 p-3 flex items-center gap-2">
								<input
									type="text"
									bind:value={labChatInput}
									disabled={isLabChatLoading}
									placeholder="Frage den Agenten zu den Generationen, Stresstests oder besprich die nächste Hypothese..."
									onkeydown={(e) => {
										if (e.key === 'Enter' && !e.shiftKey) {
											e.preventDefault();
											sendLabChatMessage();
										}
									}}
									class="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none disabled:opacity-50"
								/>
								<button
									type="button"
									disabled={isLabChatLoading || !labChatInput.trim()}
									onclick={() => sendLabChatMessage()}
									class="flex items-center justify-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 disabled:opacity-50 px-3.5 py-2 text-xs font-bold text-white transition"
								>
									<Send class="h-3.5 w-3.5" />
									<span class="hidden sm:inline">Fragen</span>
								</button>
							</div>
						</div>
					</div>
				{/if}
			</div>
		{:else if activeTab === 'experiments'}
			<!-- Tab 3: Leaderboard & SQLite Store -->
			<div class="w-full flex flex-col space-y-5 max-w-7xl mx-auto pb-16">
				<!-- Header & Interactive Filter Bar -->
				<div class="flex flex-col gap-3 border-b border-slate-800 pb-4">
					<!-- Top Bar: Title & Primary Controls -->
					<div class="flex flex-wrap items-center justify-between gap-3">
						<div>
							<h2 class="text-sm font-bold text-white flex items-center gap-2">
								<BarChart3 class="h-4 w-4 text-sky-400" />
								<span>Strategie-Leaderboard (Alle Runs & Backtest-Ergebnisse)</span>
							</h2>
							<p class="text-xs text-slate-400">Alle im Labor, über externe Agents sowie manuell im Studio durchgeführten Backtest-Runs & Strategie-Setups</p>
						</div>

						<div class="flex flex-wrap items-center gap-2 sm:gap-2.5 w-full md:w-auto">
							<!-- Source Filter Tabs -->
							<div class="flex items-center rounded-lg border border-slate-800 bg-slate-950 p-0.5">
								<button
									type="button"
									onclick={() => { leaderboardSource = 'all'; loadTopExperiments(); }}
									class="rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'all' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
								>
									Alle ({topExperiments.length})
								</button>
								<button
									type="button"
									onclick={() => { leaderboardSource = 'lab'; loadTopExperiments(); }}
									class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'lab' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
								>
									<Sparkles class="h-3 w-3" />
									<span>Labor</span>
								</button>
								<button
									type="button"
									onclick={() => { leaderboardSource = 'external'; loadTopExperiments(); }}
									class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'external' ? 'bg-emerald-600 text-white' : 'text-slate-400 hover:text-white'}"
								>
									<Bot class="h-3 w-3" />
									<span>Agent</span>
								</button>
								<button
									type="button"
									onclick={() => { leaderboardSource = 'studio'; loadTopExperiments(); }}
									class="flex items-center gap-1 rounded-md px-2.5 py-1.5 sm:py-1 text-xs font-medium transition {leaderboardSource === 'studio' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
								>
									<Sliders class="h-3 w-3" />
									<span>Studio</span>
								</button>
							</div>

							<!-- Mobile Collapsible Filter Toggle (< md) -->
							<button
								type="button"
								onclick={() => (mobileLeaderboardFiltersOpen = !mobileLeaderboardFiltersOpen)}
								class="md:hidden ml-auto flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 transition"
							>
								<Filter class="h-3.5 w-3.5 text-sky-400" />
								<span>Filter</span>
								{#if activeLeaderboardFilterCount > 0}
									<span class="rounded-full bg-sky-600 px-1.5 py-0.5 text-[10px] font-bold text-white leading-none">
										{activeLeaderboardFilterCount}
									</span>
								{/if}
								{#if mobileLeaderboardFiltersOpen}
									<ChevronUp class="h-3.5 w-3.5 text-slate-400" />
								{:else}
									<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
								{/if}
							</button>

							<!-- Only Best per Session Checkbox -->
							<label class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1.5 cursor-pointer text-xs text-slate-300 bg-slate-900 border border-slate-800 px-2.5 py-1.5 sm:px-2 sm:py-1 rounded-lg">
								<input
									type="checkbox"
									bind:checked={leaderboardBestOnly}
									onchange={loadTopExperiments}
									class="rounded border-slate-700 bg-slate-950 text-sky-500 focus:ring-0"
								/>
								<span class="text-[11px] font-medium flex items-center gap-1">
									<Trophy class="h-3 w-3 text-amber-400" />
									<span>Nur Session-Beste</span>
								</span>
							</label>

							<!-- Sort Select -->
							<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1 text-xs text-slate-400">
								<span>Sortierung:</span>
								<select
									bind:value={selectedSort}
									onchange={loadTopExperiments}
									class="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 sm:py-1 text-xs text-white"
								>
									<option value="sharpe_ratio">Sharpe Ratio</option>
									<option value="sortino_ratio">Sortino Ratio</option>
									<option value="cagr">CAGR (%)</option>
									<option value="max_drawdown_pct">Niedrigster MaxDD</option>
									<option value="win_rate">Win Rate (%)</option>
									<option value="total_return_pct">Total Return (%)</option>
									<option value="created_at">Neueste zuerst</option>
								</select>
							</div>

							<!-- Limit Select -->
							<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} items-center gap-1 text-xs text-slate-400">
								<span>Limit:</span>
								<select
									bind:value={leaderboardLimit}
									onchange={loadTopExperiments}
									class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 sm:py-1 text-xs text-white"
								>
									<option value={10}>10</option>
									<option value={25}>25</option>
									<option value={50}>50</option>
									<option value={100}>100</option>
								</select>
							</div>

							<!-- Leaderboard Chat Toggle -->
							<button
								type="button"
								onclick={() => (isLeaderboardChatOpen = !isLeaderboardChatOpen)}
								class="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 sm:py-1 text-xs font-semibold transition {isLeaderboardChatOpen ? 'border-sky-500 bg-sky-600 text-white' : 'border-slate-700 bg-slate-900 text-slate-200 hover:bg-slate-800'}"
							>
								<Bot class="h-3.5 w-3.5 {isLeaderboardChatOpen ? 'text-white' : 'text-sky-400'}" />
								<span>Chat</span>
								{#if selectedCompareRuns.length >= 2}
									<span class="rounded-full bg-emerald-500/20 border border-emerald-400/40 px-1.5 py-0.5 text-[9px] font-bold text-emerald-200 leading-none">
										{selectedCompareRuns.length} Runs
									</span>
								{/if}
							</button>
						</div>
					</div>

					<!-- Second Row: Time Horizon & Parameter Filtering Bar -->
					<div class="{mobileLeaderboardFiltersOpen ? 'flex' : 'hidden md:flex'} flex-wrap items-center justify-between gap-2.5 pt-1 text-xs text-slate-400">
						<div class="flex flex-wrap items-center gap-2 w-full md:w-auto">
							<!-- Time Horizon Presets -->
							<div class="flex items-center gap-1">
								<Calendar class="h-3.5 w-3.5 text-sky-400" />
								<span>Zeitfenster:</span>
								<select
									value={leaderboardPeriodPreset}
									onchange={(e) => handlePeriodPresetChange(e.currentTarget.value)}
									class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 sm:py-1 text-xs text-white"
								>
									<option value="all">Alle Zeiträume</option>
									<option value="2024">2024 (01/24 - 12/24)</option>
									<option value="2023">2023 (01/23 - 12/23)</option>
									<option value="last3y">Letzte 3 Jahre (2022-2024)</option>
									<option value="last5y">Letzte 5 Jahre (2020-2024)</option>
									<option value="full">Full History (2010-2025)</option>
									<option value="custom">Freie Datumswahl</option>
								</select>
							</div>

							<!-- Manual Date Inputs (From / To) -->
							<div class="flex flex-wrap items-center gap-1.5 bg-slate-900/90 border border-slate-800 rounded-lg px-2 py-1 sm:py-0.5 w-full sm:w-auto">
								<span class="text-[11px] text-slate-400">Von:</span>
								<input
									type="date"
									bind:value={leaderboardStartDate}
									onchange={handleCustomDateInput}
									class="bg-transparent border-0 text-slate-200 text-xs p-0.5 focus:ring-0 focus:outline-none min-w-0 flex-1 sm:flex-initial sm:w-28 font-mono"
								/>
								<span class="text-[11px] text-slate-500">&rarr;</span>
								<span class="text-[11px] text-slate-400">Bis:</span>
								<input
									type="date"
									bind:value={leaderboardEndDate}
									onchange={handleCustomDateInput}
									class="bg-transparent border-0 text-slate-200 text-xs p-0.5 focus:ring-0 focus:outline-none min-w-0 flex-1 sm:flex-initial sm:w-28 font-mono"
								/>
							</div>

							<!-- Minimum Test Duration Filter -->
							<div class="flex items-center gap-1">
								<Clock class="h-3.5 w-3.5 text-amber-400" />
								<span>Mindestdauer:</span>
								<select
									bind:value={leaderboardMinDays}
									onchange={loadTopExperiments}
									class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 sm:py-1 text-xs text-white"
								>
									<option value={0}>Alle Laufzeiten</option>
									<option value={30}>&ge; 1 Monat (30 Tage)</option>
									<option value={90}>&ge; 3 Monate (90 Tage)</option>
									<option value={180}>&ge; 6 Monate (180 Tage)</option>
									<option value={365}>&ge; 1 Jahr (365 Tage)</option>
									<option value={1095}>&ge; 3 Jahre</option>
									<option value={1825}>&ge; 5 Jahre</option>
									<option value={3650}>&ge; 10 Jahre</option>
								</select>
							</div>

							<!-- Strategy Filter Select -->
							<div class="flex items-center gap-1">
								<Filter class="h-3.5 w-3.5 text-sky-400" />
								<span>Strategie:</span>
								<select
									bind:value={leaderboardStrategy}
									onchange={loadTopExperiments}
									class="rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 sm:py-1 text-xs text-white"
								>
									<option value="all">Alle Strategien</option>
									{#each kbStrategies.filter((s) => s.slug !== '_global') as st}
										<option value={st.slug}>{st.label}</option>
									{/each}
								</select>
							</div>
						</div>

						<!-- Reset Filters Button if any filter active -->
						{#if leaderboardPeriodPreset !== 'all' || leaderboardStartDate || leaderboardEndDate || leaderboardMinDays > 0 || leaderboardStrategy !== 'all' || leaderboardSource !== 'all' || leaderboardBestOnly}
							<button
								type="button"
								onclick={resetLeaderboardFilters}
								class="flex items-center gap-1 text-[11px] text-slate-400 hover:text-amber-400 transition underline underline-offset-2 ml-auto"
							>
								<Undo2 class="h-3 w-3" />
								<span>Filter zurücksetzen</span>
							</button>
						{/if}
					</div>
				</div>

				{#snippet experimentDetailsDrawer(exp: any, expKey: any)}
					<div class="space-y-4 rounded-xl border border-slate-800/90 bg-slate-900/90 p-3.5 sm:p-4 text-xs font-sans">
						<!-- Drawer Header Bar -->
						<div class="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-800 pb-2.5">
							<div class="flex flex-wrap items-center gap-2">
								<Sliders class="h-4 w-4 text-sky-400" />
								<span class="font-bold text-slate-100">Vollständige Konfiguration & Parameter</span>
								<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-300">
									{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
								</span>
								<span class="text-[11px] text-slate-400 font-mono">({exp.strategy_label || exp.strategy_type || 'Custom'})</span>
								{#if exp.created_at}
									<span class="text-[11px] text-slate-500 font-mono" title={exp.created_at}>
										&bull; Erstellt: {formatCreatedAt(exp.created_at)}
									</span>
								{/if}
							</div>
							<div class="flex flex-wrap items-center gap-2 font-sans">
								<button
									type="button"
									onclick={() => copyConfigJson(exp)}
									class="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 sm:py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition"
								>
									{#if copiedExpId === expKey}
										<Check class="h-3.5 w-3.5 text-emerald-400" />
										<span class="text-emerald-400">Kopiert!</span>
									{:else}
										<Copy class="h-3.5 w-3.5 text-slate-400" />
										<span>JSON kopieren</span>
									{/if}
								</button>
								<button
									type="button"
									onclick={() => addExperimentAsSubStrategy(exp)}
									class="flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-600/20 px-2.5 py-1.5 sm:py-1 text-xs font-semibold text-purple-200 hover:bg-purple-600 hover:text-white transition"
								>
									<Plus class="h-3.5 w-3.5" />
									<span>+ Als Sub-Strategie</span>
								</button>
								<button
									type="button"
									onclick={() => loadExperimentIntoStudio(exp)}
									class="flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 sm:py-1 text-xs font-semibold text-white hover:bg-sky-500 transition"
								>
									<Sliders class="h-3.5 w-3.5" />
									<span>Im Studio laden</span>
								</button>
							</div>
						</div>

						<!-- 4-Card Responsive Parameter Grid -->
						<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
							<!-- Card 1: Setup & Legs -->
							<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
								<div class="font-bold text-sky-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
									<Layers class="h-3.5 w-3.5" />
									<span>Setup & Legs</span>
								</div>
								{#if exp.config?.sub_strategies && exp.config.sub_strategies.length > 1}
									<div class="space-y-1.5 font-mono text-[11px] mb-2">
										{#each exp.config.sub_strategies as s}
											<div class="rounded bg-purple-950/30 border border-purple-500/30 p-1.5 space-y-0.5">
												<div class="flex items-center justify-between gap-2">
													<span class="font-bold text-purple-300 font-sans">🧩 {s.name || s.id}</span>
													<span class="text-emerald-300">{Math.round((s.allocation_pct ?? 0.5) * 100)}% Allokation</span>
												</div>
												{#if Array.isArray(s.activation_rules) && s.activation_rules.length > 0}
													<div class="text-[10px] text-amber-300">Regime: {s.activation_rules.join(' & ')}</div>
												{/if}
											</div>
										{/each}
									</div>
								{/if}
								{#if exp.config?.legs && exp.config.legs.length > 0}
									<div class="space-y-1.5 font-mono text-[11px]">
										{#each exp.config.legs as leg}
											<div class="rounded bg-slate-900 border border-slate-800/80 p-1.5 flex items-center justify-between gap-2">
												<div class="flex items-center gap-1.5">
													<span class="font-bold {leg.action === 'SELL' ? 'text-rose-400' : 'text-emerald-400'}">
														{leg.action}
													</span>
													<span class="text-slate-200">{leg.option_type === 'P' ? 'PUT' : leg.option_type === 'UNDERLYING' ? 'UNDERLYING' : 'CALL'}</span>
													<span class="text-slate-400">({leg.contracts || 1}x)</span>
												</div>
												<div class="text-right text-[10px] text-slate-300">
													{#if leg.option_type !== 'UNDERLYING'}
														{#if leg.strike_offset !== undefined && leg.strike_offset !== null}
															<span>Offset: {leg.strike_offset > 0 ? `+${leg.strike_offset}` : leg.strike_offset}</span>
														{:else if leg.target_delta}
															<span>Delta: {leg.target_delta}</span>
														{/if}
														<span class="text-slate-500 ml-1">&bull; {leg.target_dte} DTE</span>
													{/if}
												</div>
											</div>
										{/each}
									</div>
								{:else}
									<div class="text-slate-500 italic text-[11px]">Keine Legs definiert</div>
								{/if}
							</div>

							<!-- Card 2: Entry-Regeln & Filter -->
							<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
								<div class="font-bold text-amber-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
									<Filter class="h-3.5 w-3.5" />
									<span>Entry & Filter</span>
								</div>
								<div class="space-y-1 text-[11px]">
									<div>
										<span class="text-slate-400">Tage:</span>
										<span class="text-slate-200 ml-1 font-mono">
											{#if exp.config?.entry_filters?.weekdays && exp.config.entry_filters.weekdays.length > 0}
												{exp.config.entry_filters.weekdays.map((d: number) => ['Mo','Di','Mi','Do','Fr','Sa','So'][d]).join(', ')}
											{:else}
												Alle Tage
											{/if}
										</span>
									</div>
									{#if exp.config?.entry_filters?.min_underlying_price}
										<div>
											<span class="text-slate-400">Min. Kurs:</span>
											<span class="text-slate-200 ml-1 font-mono">${exp.config.entry_filters.min_underlying_price}</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.min_entry_premium}
										<div>
											<span class="text-slate-400">Min. Prämie:</span>
											<span class="text-slate-200 ml-1 font-mono">${exp.config.entry_filters.min_entry_premium}</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.distance_to_sma_atr_min !== undefined && exp.config?.entry_filters?.distance_to_sma_atr_min !== null}
										<div>
											<span class="text-slate-400">SMA/ATR:</span>
											<span class="text-slate-200 ml-1 font-mono">SMA({exp.config.entry_filters.sma_period || 50}) / ATR({exp.config.entry_filters.atr_period || 14})</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.min_days_between_entries}
										<div>
											<span class="text-slate-400">Entry-Abstand:</span>
											<span class="text-slate-200 ml-1 font-mono">min. {exp.config.entry_filters.min_days_between_entries}d</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.max_entries_per_week}
										<div>
											<span class="text-slate-400">Max / Woche:</span>
											<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.max_entries_per_week}</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.max_entries_per_month}
										<div>
											<span class="text-slate-400">Max / Monat:</span>
											<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.max_entries_per_month}</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.cooldown_after_exit_days}
										<div>
											<span class="text-slate-400">Exit-Cooldown:</span>
											<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.cooldown_after_exit_days}d</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.cooldown_after_loss_days}
										<div>
											<span class="text-slate-400">Verlust-Cooldown:</span>
											<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.cooldown_after_loss_days}d</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.min_spot_move_pct_since_last_entry !== undefined && exp.config?.entry_filters?.min_spot_move_pct_since_last_entry !== null}
										<div>
											<span class="text-slate-400">Min. Kursabstand:</span>
											<span class="text-slate-200 ml-1 font-mono">{exp.config.entry_filters.min_spot_move_pct_since_last_entry}%</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.require_signal_reset}
										<div>
											<span class="text-slate-400">Signal-Reset:</span>
											<span class="text-sky-300 ml-1 font-mono">Aktiv</span>
										</div>
									{/if}
									{#if exp.config?.entry_filters?.custom_entry_rules && exp.config.entry_filters.custom_entry_rules.length > 0}
										<div class="pt-1">
											<span class="text-slate-400 block mb-0.5">Custom Entry Rules:</span>
											<div class="space-y-1">
												{#each exp.config.entry_filters.custom_entry_rules as r}
													<span class="block rounded bg-slate-900 border border-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">{r}</span>
												{/each}
											</div>
										</div>
									{/if}
								</div>
							</div>

							<!-- Card 3: Exit- & Roll-Regeln -->
							<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
								<div class="font-bold text-emerald-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
									<ShieldCheck class="h-3.5 w-3.5" />
									<span>Exit & Rolling</span>
								</div>
								<div class="space-y-1 text-[11px]">
									<div>
										<span class="text-slate-400">Take Profit:</span>
										<span class="text-emerald-400 ml-1 font-mono">
											{exp.config?.exit_rules?.profit_target_pct !== undefined && exp.config?.exit_rules?.profit_target_pct !== null ? `${(exp.config.exit_rules.profit_target_pct * 100).toFixed(0)}%` : '-'}
										</span>
									</div>
									<div>
										<span class="text-slate-400">Stop Loss:</span>
										<span class="text-rose-400 ml-1 font-mono">
											{exp.config?.exit_rules?.stop_loss_pct !== undefined && exp.config?.exit_rules?.stop_loss_pct !== null ? `${(exp.config.exit_rules.stop_loss_pct * 100).toFixed(0)}%` : '-'}
										</span>
									</div>
									<div>
										<span class="text-slate-400">DTE Exit:</span>
										<span class="text-slate-200 ml-1 font-mono">
											{exp.config?.exit_rules?.dte_limit !== undefined && exp.config?.exit_rules?.dte_limit !== null ? `${exp.config.exit_rules.dte_limit} DTE` : '-'}
										</span>
									</div>
									{#if exp.config?.roll_rules && exp.config.roll_rules.length > 0}
										<div class="pt-1">
											<span class="text-slate-400 block mb-0.5">Roll-Regeln ({exp.config.roll_rules.length}):</span>
											<div class="space-y-1">
												{#each exp.config.roll_rules as rr}
													<div class="rounded bg-slate-900 border border-slate-800 p-1 font-mono text-[10px] text-purple-300">
														{rr.trigger_event}{rr.trigger_value !== undefined && rr.trigger_value !== null ? ` ${rr.trigger_value}` : ''} &rarr; {rr.roll_action}
													</div>
												{/each}
											</div>
										</div>
									{/if}
								</div>
							</div>

							<!-- Card 4: Kapital & Portfolio -->
							<div class="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-2">
								<div class="font-bold text-sky-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
									<DollarSign class="h-3.5 w-3.5" />
									<span>Kapital & Sizing</span>
								</div>
								<div class="space-y-1 text-[11px]">
									<div>
										<span class="text-slate-400">Startkapital:</span>
										<span class="text-slate-200 ml-1 font-mono">${(exp.config?.initial_capital || 100000).toLocaleString()}</span>
									</div>
									<div>
										<span class="text-slate-400">Sizing:</span>
										<span class="text-slate-200 ml-1 font-mono">
											{#if exp.config?.sizing_mode === 'RISK_PCT'}
												Risk {((exp.config.risk_pct || 0.02) * 100).toFixed(1)}%
											{:else if exp.config?.sizing_mode === 'STATIC' || exp.config?.sizing_mode === 'FIXED_CONTRACTS'}
												STATIC ({(exp.config.legs || []).map((l: any) => l.contracts ?? 1).join(':') || exp.config.fixed_contracts || 1} Kontrakte)
											{:else}
												{exp.config?.sizing_mode || 'Risk 2%'}
											{/if}
										</span>
									</div>
									<div>
										<span class="text-slate-400">Margin:</span>
										<span class="text-slate-200 ml-1 font-mono">
											{exp.config?.margin_mode || 'PORTFOLIO'} (Max {((exp.config?.max_margin_usage_pct || 0.70) * 100).toFixed(0)}%)
										</span>
									</div>
									<div>
										<span class="text-slate-400">Slippage / Sharpe:</span>
										<span class="text-slate-200 ml-1 font-mono">${exp.config?.slippage ?? 0.05} &bull; {exp.config?.sharpe_frequency || 'DAILY'}</span>
									</div>
								</div>
							</div>
						</div>

						<!-- Regime-Aufschlüsselung (VIX & Trend SMA200 + Active Days) -->
						{#if (exp.run_id && regimeLoadingMap[Number(exp.run_id)]) || exp.regime_summary}
							{@const regSum = exp.regime_summary}
							{@const isRegLoading = exp.run_id ? regimeLoadingMap[Number(exp.run_id)] : false}
							<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2.5">
								<div class="flex flex-wrap items-center justify-between gap-2">
									<div class="font-bold text-cyan-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
										<TrendingUp class="h-3.5 w-3.5" />
										<span>Regime-Performance (Tages- / Halte-Ebene)</span>
									</div>
									{#if regSum?.active_days_benchmark}
										<div class="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-300">
											<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5">
												Investiert: <strong class="text-white">{regSum.active_days_benchmark.time_in_market_pct}%</strong>
											</span>
											<span class="rounded bg-slate-900 border border-slate-800 px-2 py-0.5">
												Sharpe (investiert): <strong class="text-cyan-400">{regSum.active_days_benchmark.strategy_sharpe_while_invested}</strong>
												<span class="text-slate-500"> vs SPX {regSum.active_days_benchmark.benchmark_sharpe_while_invested}</span>
											</span>
										</div>
									{/if}
								</div>

								{#if isRegLoading && !regSum}
									<div class="flex items-center gap-2 text-xs text-slate-400 py-2">
										<RefreshCw class="h-3.5 w-3.5 animate-spin text-cyan-400" />
										<span>Berechne Regime-Aufschlüsselung (VIX &amp; SMA200)...</span>
									</div>
								{:else if regSum}
									<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
										{#each [
											{ key: 'vix_lt_15', label: 'VIX < 15 (Ruhig)', src: regSum.vix_regime_breakdown?.vix_lt_15 },
											{ key: 'vix_15_25', label: 'VIX 15–25 (Normal)', src: regSum.vix_regime_breakdown?.vix_15_25 },
											{ key: 'vix_gte_25', label: 'VIX ≥ 25 (Stress)', src: regSum.vix_regime_breakdown?.vix_gte_25 },
											{ key: 'above_sma200', label: '≥ SMA200 (Bull)', src: regSum.trend_regime_breakdown?.above_sma200 },
											{ key: 'below_sma200', label: '< SMA200 (Bear)', src: regSum.trend_regime_breakdown?.below_sma200 }
										] as regItem}
											{#if regItem.src}
												<div class="rounded border border-slate-800 bg-slate-900/90 p-2 space-y-1">
													<div class="flex items-center justify-between gap-1">
														<span class="font-semibold text-[11px] text-slate-200 truncate">{regItem.label}</span>
														<span class="font-mono text-[10px] text-slate-500">{regItem.src.strategy_time_in_market_pct}% aktiv</span>
													</div>
													<div class="flex items-center justify-between font-mono text-[11px] pt-1 border-t border-slate-800/80">
														<span class="{regItem.src.strategy_return_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}">
															{regItem.src.strategy_return_pct >= 0 ? '+' : ''}{regItem.src.strategy_return_pct}%
														</span>
														<span class="text-sky-400">SR {regItem.src.strategy_sharpe}</span>
														<span class="text-rose-400">DD {regItem.src.strategy_max_drawdown_pct ?? 0}%</span>
													</div>
												</div>
											{/if}
										{/each}
									</div>
								{/if}
							</div>
						{/if}

						<!-- Shock Stress Tests (falls vorhanden) -->
						{#if exp.shock_results && exp.shock_results.length > 0}
							<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
								<div class="font-bold text-amber-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
									<Flame class="h-3.5 w-3.5" />
									<span>Krisen- & Shock Stress-Tests ({exp.shock_results.length})</span>
								</div>
								<div class="grid grid-cols-1 md:grid-cols-3 gap-2">
									{#each exp.shock_results as sr}
										<div class="rounded border border-slate-800 bg-slate-900/90 p-2.5 space-y-1">
											<div class="flex items-center justify-between gap-2">
												<span class="font-semibold text-slate-200 text-[11px] truncate">{sr.shock_name}</span>
												<span class="text-[10px] font-mono text-slate-400">{sr.trades_count ?? 0} Trades</span>
											</div>
											<div class="text-[10px] font-mono text-slate-500">{sr.start_date} &rarr; {sr.end_date}</div>
											<div class="flex items-center justify-between pt-1 border-t border-slate-800/80 font-mono text-[11px]">
												<span class="{sr.return_pct >= 0 ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold'}">
													Ret: {sr.return_pct >= 0 ? '+' : ''}{Number(sr.return_pct ?? 0).toFixed(1)}%
												</span>
												<span class="text-rose-400">
													MaxDD: {Number(sr.max_drawdown_pct ?? 0).toFixed(1)}%
												</span>
											</div>
										</div>
									{/each}
								</div>
							</div>
						{/if}

						<!-- Mutations-Stammbaum (Lineage) -->
						{#if exp.hypothesis_id}
							{@const lineageNodes = lineageCache[exp.hypothesis_id] || []}
							<div class="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
								<div class="flex items-center justify-between gap-2">
									<span class="font-bold text-purple-400 flex items-center gap-1.5 text-[11px] uppercase tracking-wider">
										<GitBranch class="h-3.5 w-3.5" />
										<span>Mutations-Stammbaum (Lineage)</span>
									</span>
									{#if lineageLoading[exp.hypothesis_id]}
										<span class="text-[10px] text-slate-400 italic">Lade Lineage...</span>
									{/if}
								</div>
								{#if !lineageLoading[exp.hypothesis_id] && lineageNodes.length > 0}
									<div class="flex flex-col gap-1.5">
										{#each lineageNodes as node, idx}
											{@const nodeWr = node.win_rate !== undefined && node.win_rate !== null ? (node.win_rate > 1 ? node.win_rate : node.win_rate * 100) : null}
											<div class="flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-[11px] {node.id === exp.hypothesis_id ? 'border-purple-500/50 bg-purple-950/20' : 'border-slate-800 bg-slate-900/70'}">
												<div class="flex items-center gap-2 min-w-0 flex-1">
													<span class="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] font-bold {node.id === exp.hypothesis_id ? 'text-purple-300' : 'text-slate-300'}">
														{#if idx > 0}&rarr; {/if}Gen {node.generation ?? idx}
													</span>
													{#if node.run_id}
														<span class="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-sky-300 border border-slate-700">
															Run #{node.run_id}
														</span>
													{/if}
													<span class="text-slate-200 truncate">{node.hypothesis_text}</span>
												</div>
												<div class="flex items-center gap-2 font-mono text-[10px] flex-shrink-0">
													{#if node.sharpe_ratio !== undefined && node.sharpe_ratio !== null}
														<span class="text-sky-400">SR {Number(node.sharpe_ratio).toFixed(2)}</span>
													{/if}
													{#if node.cagr !== undefined && node.cagr !== null}
														<span class="text-emerald-400">CAGR {Number(node.cagr).toFixed(1)}%</span>
													{/if}
													{#if node.max_drawdown_pct !== undefined && node.max_drawdown_pct !== null}
														<span class="text-rose-400">DD {Number(node.max_drawdown_pct).toFixed(1)}%</span>
													{/if}
													{#if nodeWr !== null}
														<span class="text-amber-400">WR {nodeWr.toFixed(0)}%</span>
													{/if}
												</div>
											</div>
										{/each}
									</div>
								{:else if !lineageLoading[exp.hypothesis_id]}
									<div class="text-[10px] text-slate-500 italic">Keine verknüpften Vorgänger-Generationen vorhanden.</div>
								{/if}
							</div>
						{/if}

						<!-- Policy Code if custom -->
						{#if exp.policy_code || exp.config?.policy_code}
							<div class="rounded-lg border border-slate-800 bg-slate-950/80 p-3 space-y-1.5">
								<div class="flex items-center justify-between text-[11px]">
									<span class="font-bold text-purple-400 flex items-center gap-1.5 uppercase tracking-wider">
										<Terminal class="h-3.5 w-3.5" />
										<span>Synthetisierter Policy Code</span>
									</span>
								</div>
								<pre class="max-h-48 overflow-y-auto rounded bg-slate-900/90 p-2 font-mono text-[10px] text-slate-300 border border-slate-800">{exp.policy_code || exp.config?.policy_code}</pre>
							</div>
						{/if}
					</div>
				{/snippet}

				<!-- Sticky/Compact Selection Action Bar & N-Run Comparison Matrix -->
				{#if selectedCompareRunIds.length > 0}
					<div class="rounded-xl border border-emerald-500/40 bg-slate-900/95 p-3 shadow-lg space-y-3">
						<div class="flex flex-wrap items-center justify-between gap-2">
							<div class="flex flex-wrap items-center gap-2 text-xs">
								<Scale class="h-4 w-4 text-emerald-400" />
								<span class="font-bold text-slate-100">
									{selectedCompareRuns.length} {selectedCompareRuns.length === 1 ? 'Run' : 'Runs'} ausgewählt
								</span>
								<div class="flex flex-wrap items-center gap-1 font-mono text-[10px]">
									{#each selectedCompareRuns as sExp}
										<span class="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-emerald-300">
											#{sExp.run_id}
											<button
												type="button"
												onclick={() => toggleCompareRun(sExp.run_id)}
												class="hover:text-white"
												title="Entfernen"
											>
												<X class="h-2.5 w-2.5" />
											</button>
										</span>
									{/each}
								</div>
								{#if selectedCompareRuns.length === 1}
									<span class="text-[11px] text-slate-400">Noch mindestens 1 Run für den Vergleich anhaken</span>
								{/if}
							</div>
							<div class="flex flex-wrap items-center gap-1.5">
								{#if selectedCompareRuns.length >= 2}
									<button
										type="button"
										onclick={() => (isCompareMatrixOpen = !isCompareMatrixOpen)}
										class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 transition"
									>
										{isCompareMatrixOpen ? 'Matrix einklappen' : 'Matrix öffnen'}
									</button>
									<button
										type="button"
										onclick={() => {
											isLeaderboardChatOpen = true;
											if (leaderboardChatMessages.length === 0) {
												sendLeaderboardChat(`Vergleiche die ausgewählten Runs (${selectedCompareRuns.map((r) => '#' + r.run_id).join(', ')}) inkl. Sortino, Shock-Tests und Regime-Stabilität.`);
											}
										}}
										class="flex items-center gap-1 rounded-lg bg-sky-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-sky-500 transition"
									>
										<Bot class="h-3.5 w-3.5" />
										<span>Im Chat vergleichen</span>
									</button>
								{/if}
								<button
									type="button"
									onclick={() => (selectedCompareRunIds = [])}
									class="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-400 hover:text-white transition"
								>
									Auswahl leeren
								</button>
							</div>
						</div>

						<!-- Kompakte N-Run Vergleichs-Matrix -->
						{#if selectedCompareRuns.length >= 2 && isCompareMatrixOpen}
							{@const bestSharpe = Math.max(...selectedCompareRuns.map((r) => Number(r.sharpe_ratio ?? -999)))}
							{@const bestSortino = Math.max(...selectedCompareRuns.map((r) => Number(r.sortino_ratio ?? -999)))}
							{@const bestDd = Math.max(...selectedCompareRuns.map((r) => Number(r.max_drawdown_pct ?? -999)))}

							<!-- Mobile Compact Comparison Cards (< md) -->
							<div class="md:hidden space-y-2">
								{#each selectedCompareRuns as cExp}
									{@const cPills = getCoreParamPills(cExp)}
									{@const wShock = getWorstShock(cExp)}
									{@const reg = cExp.regime_summary}
									{@const isRegBusy = cExp.run_id ? regimeLoadingMap[Number(cExp.run_id)] : false}
									<div class="rounded-lg border border-slate-800 bg-slate-950/90 p-2.5 space-y-2 text-[11px]">
										<div class="flex items-center justify-between gap-2">
											<span class="font-mono font-bold text-slate-100">Run #{cExp.run_id} <span class="text-slate-400 font-normal">({cExp.strategy_label || cExp.strategy_type})</span></span>
											{#if wShock}
												<span class="font-mono text-[10px] text-rose-400">Worst Shock: {wShock.dd.toFixed(1)}%</span>
											{/if}
										</div>
										{#if cPills.length > 0}
											<div class="flex flex-wrap gap-1 font-mono text-[9px]">
												{#each cPills as p}
													<span class="rounded border px-1 py-0.5 {p.cls}">{p.label}</span>
												{/each}
											</div>
										{/if}
										<div class="grid grid-cols-5 gap-1 rounded bg-slate-900/90 p-1.5 text-center font-mono text-[10px]">
											<div>
												<span class="block font-sans text-[8px] text-slate-500">Sharpe</span>
												<span class="font-bold {Number(cExp.sharpe_ratio) === bestSharpe ? 'text-emerald-300 underline' : 'text-sky-400'}">{Number(cExp.sharpe_ratio ?? 0).toFixed(2)}</span>
											</div>
											<div>
												<span class="block font-sans text-[8px] text-slate-500">Sortino</span>
												<span class="font-bold {Number(cExp.sortino_ratio) === bestSortino ? 'text-emerald-300 underline' : 'text-cyan-400'}">{Number(cExp.sortino_ratio ?? 0).toFixed(2)}</span>
											</div>
											<div>
												<span class="block font-sans text-[8px] text-slate-500">CAGR</span>
												<span class="font-bold text-emerald-400">{Number(cExp.cagr ?? 0).toFixed(1)}%</span>
											</div>
											<div>
												<span class="block font-sans text-[8px] text-slate-500">MaxDD</span>
												<span class="font-bold {Number(cExp.max_drawdown_pct) === bestDd ? 'text-emerald-300 underline' : 'text-rose-400'}">{Number(cExp.max_drawdown_pct ?? 0).toFixed(1)}%</span>
											</div>
											<div>
												<span class="block font-sans text-[8px] text-slate-500">Win</span>
												<span class="font-bold text-amber-400">{((cExp.win_rate > 1 ? cExp.win_rate : (cExp.win_rate ?? 0) * 100)).toFixed(0)}%</span>
											</div>
										</div>
										{#if isRegBusy && !reg}
											<div class="text-[10px] text-cyan-400 flex items-center gap-1.5">
												<RefreshCw class="h-3 w-3 animate-spin" />
												<span>Lade Regime-Daten...</span>
											</div>
										{:else if reg}
											<div class="grid grid-cols-3 gap-1 font-mono text-[9px] text-slate-300">
												<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
													<span class="block text-slate-500">VIX &lt; 15</span>
													<span>{reg.vix_regime_breakdown?.vix_lt_15 ? `${reg.vix_regime_breakdown.vix_lt_15.strategy_return_pct}% (SR ${reg.vix_regime_breakdown.vix_lt_15.strategy_sharpe})` : '-'}</span>
												</div>
												<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
													<span class="block text-slate-500">VIX ≥ 25</span>
													<span class="text-rose-300">{reg.vix_regime_breakdown?.vix_gte_25 ? `${reg.vix_regime_breakdown.vix_gte_25.strategy_return_pct}% (DD ${reg.vix_regime_breakdown.vix_gte_25.strategy_max_drawdown_pct ?? 0}%)` : '-'}</span>
												</div>
												<div class="rounded bg-slate-900 p-1 border border-slate-800/80">
													<span class="block text-slate-500">&lt; SMA200</span>
													<span>{reg.trend_regime_breakdown?.below_sma200 ? `${reg.trend_regime_breakdown.below_sma200.strategy_return_pct}% (DD ${reg.trend_regime_breakdown.below_sma200.strategy_max_drawdown_pct ?? 0}%)` : '-'}</span>
												</div>
											</div>
										{/if}
									</div>
								{/each}
							</div>

							<!-- Desktop Compact Comparison Matrix (>= md) -->
							<div class="hidden md:block overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/90">
								<table class="w-full text-left text-[11px] font-mono">
									<thead class="bg-slate-900/90 text-[10px] uppercase text-slate-400 border-b border-slate-800 font-sans">
										<tr>
											<th class="p-2">Run</th>
											<th class="p-2">Parameter-DNA</th>
											<th class="p-2">Sharpe</th>
											<th class="p-2">Sortino</th>
											<th class="p-2">CAGR</th>
											<th class="p-2">Max DD</th>
											<th class="p-2">Win</th>
											<th class="p-2">Worst Shock</th>
											<th class="p-2">VIX &lt; 15</th>
											<th class="p-2">VIX ≥ 25</th>
											<th class="p-2">&lt; SMA200</th>
										</tr>
									</thead>
									<tbody class="divide-y divide-slate-800/80">
										{#each selectedCompareRuns as cExp}
											{@const cPills = getCoreParamPills(cExp)}
											{@const wShock = getWorstShock(cExp)}
											{@const reg = cExp.regime_summary}
											{@const isRegBusy = cExp.run_id ? regimeLoadingMap[Number(cExp.run_id)] : false}
											<tr class="hover:bg-slate-900/60">
												<td class="p-2 font-bold text-slate-100 whitespace-nowrap">
													#{cExp.run_id}
													<span class="block font-sans text-[9px] font-normal text-slate-400">{cExp.strategy_label || cExp.strategy_type}</span>
												</td>
												<td class="p-2 font-sans">
													<div class="flex flex-wrap gap-1 font-mono text-[9px]">
														{#each cPills as p}
															<span class="rounded border px-1 py-0.5 {p.cls}">{p.label}</span>
														{/each}
													</div>
												</td>
												<td class="p-2 font-bold {Number(cExp.sharpe_ratio) === bestSharpe ? 'text-emerald-300 underline' : 'text-sky-400'}">
													{Number(cExp.sharpe_ratio ?? 0).toFixed(2)}
												</td>
												<td class="p-2 font-bold {Number(cExp.sortino_ratio) === bestSortino ? 'text-emerald-300 underline' : 'text-cyan-400'}">
													{Number(cExp.sortino_ratio ?? 0).toFixed(2)}
												</td>
												<td class="p-2 text-emerald-400">{Number(cExp.cagr ?? 0).toFixed(1)}%</td>
												<td class="p-2 {Number(cExp.max_drawdown_pct) === bestDd ? 'text-emerald-300 underline font-bold' : 'text-rose-400'}">
													{Number(cExp.max_drawdown_pct ?? 0).toFixed(1)}%
												</td>
												<td class="p-2 text-amber-400">{((cExp.win_rate > 1 ? cExp.win_rate : (cExp.win_rate ?? 0) * 100)).toFixed(0)}%</td>
												<td class="p-2 whitespace-nowrap">
													{#if wShock}
														<span class="text-rose-400 font-bold">{wShock.dd.toFixed(1)}%</span>
														<span class="block text-[9px] font-sans text-slate-500 truncate max-w-[110px]" title={wShock.name}>{wShock.name}</span>
													{:else}
														<span class="text-slate-600">-</span>
													{/if}
												</td>
												<td class="p-2 whitespace-nowrap">
													{#if isRegBusy && !reg}
														<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
													{:else if reg?.vix_regime_breakdown?.vix_lt_15}
														{@const v15 = reg.vix_regime_breakdown.vix_lt_15}
														<span class="{v15.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{v15.strategy_return_pct >= 0 ? '+' : ''}{v15.strategy_return_pct}%</span>
														<span class="block text-[9px] text-slate-400">SR {v15.strategy_sharpe} &bull; {v15.strategy_time_in_market_pct}%</span>
													{:else}
														<span class="text-slate-600">-</span>
													{/if}
												</td>
												<td class="p-2 whitespace-nowrap">
													{#if isRegBusy && !reg}
														<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
													{:else if reg?.vix_regime_breakdown?.vix_gte_25}
														{@const v25 = reg.vix_regime_breakdown.vix_gte_25}
														<span class="{v25.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{v25.strategy_return_pct >= 0 ? '+' : ''}{v25.strategy_return_pct}%</span>
														<span class="block text-[9px] text-rose-400/80">DD {v25.strategy_max_drawdown_pct ?? 0}%</span>
													{:else}
														<span class="text-slate-600">-</span>
													{/if}
												</td>
												<td class="p-2 whitespace-nowrap">
													{#if isRegBusy && !reg}
														<RefreshCw class="h-3 w-3 animate-spin text-cyan-400" />
													{:else if reg?.trend_regime_breakdown?.below_sma200}
														{@const b200 = reg.trend_regime_breakdown.below_sma200}
														<span class="{b200.strategy_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}">{b200.strategy_return_pct >= 0 ? '+' : ''}{b200.strategy_return_pct}%</span>
														<span class="block text-[9px] text-slate-400">DD {b200.strategy_max_drawdown_pct ?? 0}%</span>
													{:else}
														<span class="text-slate-600">-</span>
													{/if}
												</td>
											</tr>
										{/each}
									</tbody>
								</table>
							</div>
						{/if}
					</div>
				{/if}

				<!-- Mobile Card View (< md) -->
				<div class="md:hidden space-y-3">
					{#each topExperiments as exp}
						{@const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id}
						{@const isExpanded = expandedExpId === expKey}
						{@const pills = getCoreParamPills(exp)}
						{@const periodStart = exp.start_date || exp.config?.start_date}
						{@const periodEnd = exp.end_date || exp.config?.end_date}
						{@const isChecked = exp.run_id ? selectedCompareRunIds.includes(Number(exp.run_id)) : false}
						<div class="rounded-xl border {isChecked ? 'border-emerald-500/60 bg-slate-900' : 'border-slate-800 bg-slate-900/85'} p-3.5 shadow-lg space-y-3">
							<!-- Top Badges -->
							<div class="flex flex-wrap items-center justify-between gap-2">
								<div class="flex flex-wrap items-center gap-1.5">
									{#if exp.run_id}
										<label class="inline-flex items-center gap-1 cursor-pointer rounded bg-slate-950/90 border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] font-bold text-slate-200">
											<input
												type="checkbox"
												checked={isChecked}
												onchange={() => toggleCompareRun(exp.run_id)}
												class="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-emerald-500 focus:ring-0"
												title="Für Vergleich auswählen"
											/>
											<span>Run #{exp.run_id}</span>
										</label>
									{/if}
									{#if exp.source === 'EXTERNAL' || exp.session_id?.startsWith('ext_')}
										<span class="inline-flex items-center gap-1 rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/30">
											<Bot class="h-2.5 w-2.5 text-emerald-400" />
											<span>Agent</span>
										</span>
										{#if exp.is_best_in_session}
											<span class="inline-flex items-center gap-1 text-[10px] font-bold text-amber-400">
												<Trophy class="h-2.5 w-2.5" />
												<span>Bester</span>
											</span>
										{/if}
									{:else if exp.source === 'LAB' || (exp.session_id && exp.session_id !== 'studio_manual')}
										<span class="inline-flex items-center gap-1 rounded bg-purple-500/20 px-2 py-0.5 text-[10px] font-bold text-purple-300 border border-purple-500/30">
											<Sparkles class="h-2.5 w-2.5 text-purple-400" />
											<span>Labor Gen {exp.generation}</span>
										</span>
										{#if exp.is_best_in_session}
											<span class="inline-flex items-center gap-1 text-[10px] font-bold text-amber-400">
												<Trophy class="h-2.5 w-2.5" />
												<span>Bester</span>
											</span>
										{/if}
									{:else}
										<span class="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold text-slate-300 border border-slate-700">
											<Sliders class="h-2.5 w-2.5 text-slate-400" />
											<span>Studio</span>
										</span>
									{/if}
									<button
										type="button"
										onclick={() => { leaderboardStrategy = exp.strategy_type || 'custom'; loadTopExperiments(); }}
										class="rounded bg-sky-500/10 border border-sky-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300"
									>
										{exp.strategy_label || exp.strategy_type || 'Custom'}
									</button>
									<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[10px] font-bold text-indigo-300">
										{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
									</span>
									{#if exp.shock_results && exp.shock_results.length > 0}
										<span class="inline-flex items-center gap-0.5 rounded bg-amber-500/10 border border-amber-500/30 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
											<Flame class="h-2.5 w-2.5" />
											{exp.shock_results.length} Shocks
										</span>
									{/if}
									{#if exp.kb_hypothesis_id}
										<button
											type="button"
											onclick={() => openKnowledgeEntry(exp.kb_hypothesis_id)}
											class="rounded bg-emerald-500/10 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300"
										>
											Wiki: {exp.kb_hypothesis_id}
										</button>
									{/if}
								</div>
							</div>

							<!-- Title & Rationale -->
							<div>
								<div class="text-xs font-semibold text-slate-100 leading-snug">{exp.hypothesis_text}</div>
								{#if exp.session_goal && exp.session_id !== 'studio_manual'}
									<div class="text-[10px] text-slate-400 italic mt-0.5">Ziel: "{exp.session_goal}"</div>
								{:else if exp.economic_rationale}
									<div class="text-[10px] text-slate-400 italic mt-0.5">{exp.economic_rationale}</div>
								{/if}
								{#if pills.length > 0}
									<div class="mt-2 flex flex-wrap items-center gap-1 font-mono text-[10px]">
										{#each pills as pill}
											<span class="rounded border px-1.5 py-0.5 font-semibold {pill.cls}">
												{pill.label}
											</span>
										{/each}
									</div>
								{/if}
							</div>

							<!-- 5-Column KPI Grid -->
							<div class="grid grid-cols-5 gap-1 rounded-lg border border-slate-800/90 bg-slate-950/70 p-2 text-center font-mono text-[11px]">
								<div>
									<span class="block font-sans text-[9px] uppercase text-slate-500">Sharpe</span>
									<span class="font-bold text-sky-400">{exp.sharpe_ratio?.toFixed(2)}</span>
								</div>
								<div>
									<span class="block font-sans text-[9px] uppercase text-slate-500">Sortino</span>
									<span class="font-bold text-cyan-400">{Number(exp.sortino_ratio ?? 0).toFixed(2)}</span>
								</div>
								<div>
									<span class="block font-sans text-[9px] uppercase text-slate-500">CAGR</span>
									<span class="font-bold text-emerald-400">{exp.cagr?.toFixed(1)}%</span>
								</div>
								<div>
									<span class="block font-sans text-[9px] uppercase text-slate-500">MaxDD</span>
									<span class="font-bold text-rose-400">{exp.max_drawdown_pct?.toFixed(1)}%</span>
								</div>
								<div>
									<span class="block font-sans text-[9px] uppercase text-slate-500">Win</span>
									<span class="font-bold text-amber-400">{((exp.win_rate !== undefined && exp.win_rate !== null ? (exp.win_rate > 1 ? exp.win_rate : exp.win_rate * 100) : 0)).toFixed(0)}%</span>
								</div>
							</div>

							<!-- Footer: Meta & Actions -->
							<div class="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-slate-800/80">
								<div class="flex items-center gap-3 font-mono text-[10px] text-slate-400">
									<span>Trades: <strong class="text-slate-200">{exp.total_trades ?? '-'}</strong></span>
									{#if periodStart && periodEnd}
										<div class="flex flex-col leading-tight">
											<span>{periodStart}</span>
											<span class="text-slate-500">&rarr; {periodEnd}</span>
										</div>
									{/if}
								</div>

								<div class="flex items-center gap-1.5 ml-auto">
									<button
										type="button"
										onclick={() => addExperimentAsSubStrategy(exp)}
										title="Diesen Run als zusätzliche Sub-Strategie ins Studio hinzufügen"
										class="rounded-lg border border-purple-500/40 bg-purple-600/20 px-2 py-1.5 text-[11px] font-semibold text-purple-300 hover:bg-purple-600 hover:text-white transition"
									>
										+ Sub
									</button>
									<button
										type="button"
										onclick={() => loadExperimentIntoStudio(exp)}
										class="rounded-lg bg-sky-600/30 px-2.5 py-1.5 text-[11px] font-semibold text-sky-300 hover:bg-sky-600 hover:text-white transition"
									>
										Im Studio öffnen
									</button>
									<button
										type="button"
										onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
										class="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition"
									>
										{isExpanded ? 'Schließen' : 'Details'}
									</button>
								</div>
							</div>

							{#if isExpanded}
								<div class="pt-1">
									{@render experimentDetailsDrawer(exp, expKey)}
								</div>
							{/if}
						</div>
					{/each}

					{#if isLeaderboardLoading && topExperiments.length === 0}
						<div class="space-y-3">
							{#each [1, 2, 3] as _}
								<div class="rounded-xl border border-slate-800 bg-slate-900/60 p-4 animate-pulse space-y-2.5">
									<div class="flex gap-2">
										<div class="h-4 w-20 rounded bg-slate-800"></div>
										<div class="h-4 w-24 rounded bg-slate-800"></div>
									</div>
									<div class="h-3.5 w-3/4 rounded bg-slate-800"></div>
									<div class="h-10 w-full rounded-lg bg-slate-800/70"></div>
								</div>
							{/each}
						</div>
					{:else if topExperiments.length === 0}
						<div class="rounded-xl border border-slate-800 bg-slate-900/80 p-8 text-center text-slate-500 italic text-xs">
							Keine Experimente für diesen Filter gefunden. Starte einen Lauf im Studio oder führe eine Forschung im Labor durch!
						</div>
					{/if}
				</div>

				<!-- Desktop Table View (>= md) -->
				<div class="hidden md:block overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/80 p-4 shadow-xl">
					<table class="w-full text-left text-xs">
						<thead class="sticky top-0 bg-slate-900 text-[10px] uppercase text-slate-400 border-b border-slate-800">
							<tr>
								<th class="p-2.5 w-8 text-center" title="Für Vergleich auswählen">
									<Scale class="h-3.5 w-3.5 text-slate-500 mx-auto" />
								</th>
								<th class="p-2.5 w-8"></th>
								<th class="p-2.5">Quelle & Strategie</th>
								<th class="p-2.5">Run / Setup & Parameter-DNA</th>
								<th class="p-2.5">Sharpe</th>
								<th class="p-2.5">Sortino</th>
								<th class="p-2.5">CAGR</th>
								<th class="p-2.5">Max DD</th>
								<th class="p-2.5">Win Rate</th>
								<th class="p-2.5">Trades</th>
								<th class="p-2.5">Test-Zeitraum</th>
								<th class="p-2.5 text-right">Aktion</th>
							</tr>
						</thead>
						<tbody class="divide-y divide-slate-800 font-mono text-[11px]">
							{#each topExperiments as exp}
								{@const expKey = exp.run_id ?? exp.id ?? exp.hypothesis_id}
								{@const isExpanded = expandedExpId === expKey}
								{@const isChecked = exp.run_id ? selectedCompareRunIds.includes(Number(exp.run_id)) : false}
								{@const pills = getCoreParamPills(exp)}
								{@const periodStart = exp.start_date || exp.config?.start_date}
								{@const periodEnd = exp.end_date || exp.config?.end_date}
								<tr class="hover:bg-slate-800/40 transition-colors {isChecked ? 'bg-emerald-950/20' : isExpanded ? 'bg-slate-800/30' : ''}">
									<!-- Compare Checkbox -->
									<td class="p-2 text-center w-8">
										{#if exp.run_id}
											<input
												type="checkbox"
												checked={isChecked}
												onchange={() => toggleCompareRun(exp.run_id)}
												class="h-3.5 w-3.5 cursor-pointer rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-0"
												title="Run #{exp.run_id} für Vergleich auswählen"
											/>
										{/if}
									</td>

									<!-- Expand / Collapse Toggle -->
									<td class="p-2 text-center w-8">
										<button
											type="button"
											onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
											class="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white transition"
											title={isExpanded ? 'Details zuklappen' : 'Parameter & Details aufklappen'}
										>
											{#if isExpanded}
												<ChevronUp class="h-3.5 w-3.5 text-sky-400" />
											{:else}
												<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
											{/if}
										</button>
									</td>

									<!-- Source & Archetype -->
									<td class="p-2.5 font-sans whitespace-nowrap">
										<div class="flex flex-col gap-1 items-start">
											{#if exp.run_id}
										<span class="rounded bg-slate-950/90 border border-slate-700 px-1.5 py-0.5 font-mono text-[10px] font-bold text-slate-200">
											Run #{exp.run_id}
										</span>
									{/if}
									{#if exp.source === 'EXTERNAL' || exp.session_id?.startsWith('ext_')}
												<div class="flex items-center gap-1.5">
													<span class="inline-flex items-center gap-1 rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/30">
														<Bot class="h-2.5 w-2.5 text-emerald-400" />
														<span>Agent</span>
													</span>
													{#if exp.is_best_in_session}
														<span class="inline-flex items-center gap-1 text-[9px] font-bold text-amber-400">
															<Trophy class="h-2.5 w-2.5" />
															<span>Bester Run</span>
														</span>
													{/if}
												</div>
											{:else if exp.source === 'LAB' || (exp.session_id && exp.session_id !== 'studio_manual')}
												<div class="flex items-center gap-1.5">
													<span class="inline-flex items-center gap-1 rounded bg-purple-500/20 px-2 py-0.5 text-[10px] font-bold text-purple-300 border border-purple-500/30">
														<Sparkles class="h-2.5 w-2.5 text-purple-400" />
														<span>Labor Gen {exp.generation}</span>
													</span>
													{#if exp.is_best_in_session}
														<span class="inline-flex items-center gap-1 text-[9px] font-bold text-amber-400">
															<Trophy class="h-2.5 w-2.5" />
															<span>Bester Run</span>
														</span>
													{/if}
												</div>
											{:else}
												<span class="inline-flex items-center gap-1 rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold text-slate-300 border border-slate-700">
													<Sliders class="h-2.5 w-2.5 text-slate-400" />
													<span>Studio</span>
												</span>
											{/if}
											<div class="flex flex-wrap items-center gap-1">
												<button
													type="button"
													onclick={() => { leaderboardStrategy = exp.strategy_type || 'custom'; loadTopExperiments(); }}
													title="Nach dieser Strategie filtern"
													class="rounded bg-sky-500/10 border border-sky-500/30 px-1.5 py-0.5 text-[9px] font-semibold text-sky-300 hover:bg-sky-500/20 transition"
												>
													{exp.strategy_label || exp.strategy_type || 'Custom'}
												</button>
												<span class="rounded bg-indigo-500/15 border border-indigo-500/30 px-1.5 py-0.5 font-mono text-[9px] font-bold text-indigo-300">
													{exp.config?.symbol || inferSymbolFromConfig(exp.config)}
												</span>
												{#if exp.shock_results && exp.shock_results.length > 0}
													<span title={`${exp.shock_results.length} Shock Stress-Tests vorhanden`} class="inline-flex items-center gap-0.5 rounded bg-amber-500/10 border border-amber-500/30 px-1.5 py-0.5 text-[9px] font-medium text-amber-300">
														<Flame class="h-2.5 w-2.5" />
														{exp.shock_results.length}
													</span>
												{/if}
												{#if exp.kb_hypothesis_id}
													<button
														type="button"
														onclick={() => openKnowledgeEntry(exp.kb_hypothesis_id)}
														title="Zugehörige Hypothesen-Akte im Strategie-Wiki öffnen"
														class="rounded bg-emerald-500/10 border border-emerald-500/30 px-1.5 py-0.5 text-[9px] font-bold text-emerald-300 hover:bg-emerald-500/20 transition"
													>
														Wiki: {exp.kb_hypothesis_id}
													</button>
												{/if}
											</div>
										</div>
									</td>

									<!-- Hypothesis & Core Parameter DNA -->
									<td class="p-2.5 font-sans min-w-[240px]">
										<div class="font-medium text-slate-200">{exp.hypothesis_text}</div>
										{#if exp.session_goal && exp.session_id !== 'studio_manual'}
											<div class="text-[10px] text-slate-400 italic">Ziel: "{exp.session_goal}"</div>
										{:else if exp.economic_rationale}
											<div class="text-[10px] text-slate-400 italic">{exp.economic_rationale}</div>
										{/if}

										<!-- Core-4 Parameter DNA Badges -->
										{#if pills.length > 0}
											<div class="mt-1.5 flex flex-wrap items-center gap-1 font-mono text-[10px]">
												{#each pills as pill}
													<span class="rounded border px-1.5 py-0.5 font-semibold {pill.cls}">
														{pill.label}
													</span>
												{/each}
											</div>
										{/if}
									</td>

									<!-- Metrics -->
									<td class="p-2.5 font-bold text-sky-400">{exp.sharpe_ratio?.toFixed(2)}</td>
									<td class="p-2.5 font-bold text-cyan-400">{Number(exp.sortino_ratio ?? 0).toFixed(2)}</td>
									<td class="p-2.5 text-emerald-400">{exp.cagr?.toFixed(1)}%</td>
									<td class="p-2.5 text-rose-400">{exp.max_drawdown_pct?.toFixed(1)}%</td>
									<td class="p-2.5 text-amber-400">{((exp.win_rate !== undefined && exp.win_rate !== null ? (exp.win_rate > 1 ? exp.win_rate : exp.win_rate * 100) : 0)).toFixed(0)}%</td>
									<td class="p-2.5 text-slate-300">{exp.total_trades ?? '-'}</td>

									<!-- Test Period (Start to End, two-line) -->
									<td class="p-2.5 font-mono text-[10px] whitespace-nowrap text-slate-300">
										{#if periodStart && periodEnd}
											<div class="flex flex-col leading-tight">
												<span>{periodStart}</span>
												<span class="text-slate-400">&rarr; {periodEnd}</span>
											</div>
										{:else}
											<span class="text-slate-500 italic">-</span>
										{/if}
									</td>

									<!-- Actions -->
									<td class="p-2.5 text-right whitespace-nowrap">
										<div class="flex items-center justify-end gap-1.5">
											<button
												type="button"
												onclick={() => addExperimentAsSubStrategy(exp)}
												title="Diesen Run als zusätzliche Sub-Strategie ins Studio hinzufügen"
												class="rounded border border-purple-500/40 bg-purple-600/20 px-2 py-1 text-[11px] font-semibold text-purple-300 hover:bg-purple-600 hover:text-white transition font-sans"
											>
												+ Sub
											</button>
											<button
												onclick={() => loadExperimentIntoStudio(exp)}
												class="rounded bg-sky-600/30 px-2.5 py-1 text-[11px] font-semibold text-sky-400 hover:bg-sky-600 hover:text-white transition font-sans"
											>
												Im Studio öffnen
											</button>
											<button
												type="button"
												onclick={() => toggleExpandRow(expKey, exp.hypothesis_id, exp.run_id)}
												class="rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] font-medium text-slate-300 hover:bg-slate-700 hover:text-white transition font-sans"
											>
												{isExpanded ? 'Schließen' : 'Details'}
											</button>
										</div>
									</td>
								</tr>

								<!-- Expandable Detailed Configuration Drawer -->
								{#if isExpanded}
									<tr class="bg-slate-950/70 border-b border-slate-800">
										<td colspan="12" class="p-4 font-sans">
											{@render experimentDetailsDrawer(exp, expKey)}
										</td>
									</tr>
								{/if}
							{/each}
							{#if isLeaderboardLoading && topExperiments.length === 0}
								<tr>
									<td colspan="12" class="p-8 text-center text-slate-400 font-sans text-xs">
										<span class="inline-flex items-center gap-2">
											<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
											<span>Lade Leaderboard-Experimente...</span>
										</span>
									</td>
								</tr>
							{:else if topExperiments.length === 0}
								<tr>
									<td colspan="12" class="p-8 text-center text-slate-500 italic font-sans text-xs">
										Keine Experimente für diesen Filter gefunden. Starte einen Lauf im Studio oder führe eine Forschung im Labor durch!
									</td>
								</tr>
							{/if}
						</tbody>
					</table>
				</div>

				<!-- Responsive Leaderboard Chat Drawer (Desktop Side Drawer / Mobile Full Sheet) -->
				{#if isLeaderboardChatOpen}
					<div class="fixed inset-0 md:inset-auto md:top-16 md:right-4 md:bottom-4 z-50 md:w-[420px] flex flex-col bg-slate-950 md:rounded-2xl border-0 md:border border-slate-700/90 shadow-2xl overflow-hidden">
						<!-- Chat Header -->
						<div class="flex items-center justify-between gap-2 border-b border-slate-800 bg-slate-900 px-4 py-3">
							<div class="min-w-0">
								<div class="flex items-center gap-2">
									<Bot class="h-4 w-4 text-sky-400 shrink-0" />
									<span class="text-xs font-bold text-white truncate">Leaderboard-Assistent</span>
								</div>
								<div class="mt-1 flex flex-wrap items-center gap-1.5">
									{#if selectedCompareRuns.length >= 2}
										<span class="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
											Fokus: {selectedCompareRuns.map((r) => '#' + r.run_id).join(' vs. ')}
										</span>
									{:else}
										<span class="inline-flex items-center gap-1 rounded bg-sky-500/15 border border-sky-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-sky-300">
											Kontext: Aktuelle Filter ({topExperiments.length} Runs)
										</span>
									{/if}
								</div>
							</div>
							<div class="flex items-center gap-1.5 shrink-0">
								{#if leaderboardChatMessages.length > 0}
									<button
										type="button"
										onclick={() => (leaderboardChatMessages = [])}
										class="rounded-lg border border-slate-700 bg-slate-800 px-2 py-1 text-[10px] text-slate-300 hover:text-white transition"
									>
										Leeren
									</button>
								{/if}
								<button
									type="button"
									onclick={() => (isLeaderboardChatOpen = false)}
									class="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white transition"
									title="Chat schließen"
								>
									<X class="h-4 w-4" />
								</button>
							</div>
						</div>

						<!-- Chat Messages -->
						<div
							bind:this={leaderboardChatScrollArea}
							class="flex-1 overflow-y-auto p-3.5 space-y-3 text-xs"
						>
							{#if leaderboardChatMessages.length === 0}
								<div class="rounded-xl border border-slate-800 bg-slate-900/70 p-3 space-y-2.5 text-slate-300">
									<p class="leading-relaxed">
										{#if selectedCompareRuns.length >= 2}
											Ich analysiere gezielt deine <strong>{selectedCompareRuns.length} markierten Runs</strong> ({selectedCompareRuns.map((r) => '#' + r.run_id).join(', ')}) inkl. Sortino, Shock-Tests und Regime-Daten.
										{:else}
											Ich sehe deine <strong>aktuell gefilterten {topExperiments.length} Runs</strong> im Leaderboard. Markiere 2+ Runs per Checkbox für einen direkten Vergleich oder stelle mir Fragen zur aktuellen Auswahl.
										{/if}
									</p>
									<div class="flex flex-wrap gap-1.5 pt-1">
										{#if selectedCompareRuns.length >= 2}
											<button
												type="button"
												onclick={() => sendLeaderboardChat('Vergleiche die markierten Runs hinsichtlich Sortino, Tail-Risiko in Shock-Tests und Regime-Stabilität.')}
												class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-sky-300 hover:bg-slate-800 text-left transition"
											>
												Tail-Risiko &amp; Sortino vergleichen
											</button>
											<button
												type="button"
												onclick={() => sendLeaderboardChat('Wie haben die markierten Runs im Bärenmarkt (close < sma(200)) performt?')}
												class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-cyan-300 hover:bg-slate-800 text-left transition"
											>
												Bei close &lt; sma(200) prüfen
											</button>
										{:else}
											<button
												type="button"
												onclick={() => sendLeaderboardChat('Welcher der aktuell gefilterten Runs bietet das beste Verhältnis aus Sortino, Sharpe und Crash-Resilienz?')}
												class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-sky-300 hover:bg-slate-800 text-left transition"
											>
												Bester Run nach Risiko-Profil?
											</button>
											<button
												type="button"
												onclick={() => sendLeaderboardChat('Welche Parameter-Muster fallen bei den Top-Runs in diesem Filter auf?')}
												class="rounded-lg border border-slate-700 bg-slate-800/90 px-2.5 py-1.5 text-[11px] text-emerald-300 hover:bg-slate-800 text-left transition"
											>
												Parameter-Muster erkennen
											</button>
										{/if}
									</div>
								</div>
							{:else}
								{#each leaderboardChatMessages as msg}
									<div class="flex {msg.role === 'user' ? 'justify-end' : 'justify-start'}">
										<div class="max-w-[90%] rounded-xl px-3 py-2 {msg.role === 'user' ? 'bg-sky-600 text-white' : 'bg-slate-900 border border-slate-800 text-slate-200'}">
											{#if msg.role === 'assistant'}
												<div class="prose prose-invert prose-xs max-w-none whitespace-pre-wrap leading-relaxed">{msg.text}</div>
											{:else}
												<div class="whitespace-pre-wrap">{msg.text}</div>
											{/if}
										</div>
									</div>
								{/each}
								{#if isLeaderboardChatLoading}
									<div class="flex justify-start">
										<div class="rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 text-slate-400 flex items-center gap-2">
											<RefreshCw class="h-3.5 w-3.5 animate-spin text-sky-400" />
											<span>Analysiere Runs &amp; Regimes...</span>
										</div>
									</div>
								{/if}
							{/if}
						</div>

						<!-- Chat Input -->
						<form
							onsubmit={(e) => { e.preventDefault(); sendLeaderboardChat(); }}
							class="border-t border-slate-800 bg-slate-900 p-3 flex items-center gap-2"
						>
							<input
								type="text"
								bind:value={leaderboardChatInput}
								placeholder={selectedCompareRuns.length >= 2 ? 'Frage zu den markierten Runs (z. B. vix < 12)...' : 'Frage zur aktuellen Filterauswahl...'}
								class="flex-1 min-w-0 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
							/>
							<button
								type="submit"
								disabled={isLeaderboardChatLoading || !leaderboardChatInput.trim()}
								class="rounded-xl bg-sky-600 p-2 text-white hover:bg-sky-500 disabled:opacity-40 transition shrink-0"
								title="Senden"
							>
								<Send class="h-4 w-4" />
							</button>
						</form>
					</div>
				{/if}
			</div>
		{:else if activeTab === 'knowledge'}
			<!-- Tab 4: Modular LLM-Wiki Knowledge Base -->
			<div class="w-full flex flex-col space-y-4 max-w-7xl mx-auto pb-16">
				<div class="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
					<div>
						<h2 class="text-sm font-bold text-white flex items-center gap-2">
							<Bookmark class="h-4 w-4 text-sky-400" />
							<span>Knowledge Base (Modulares 8-Domänen LLM-Wiki)</span>
						</h2>
						<p class="text-xs text-slate-400">
							Session-übergreifende Hypothesen-Akten & destillierte Insights &bull; Dead-Ends & Open-Loops First &bull; Single Source of Truth im YAML-Frontmatter
						</p>
					</div>

					<div class="flex flex-wrap items-center gap-2 w-full md:w-auto">
						<input
							type="text"
							bind:value={kbSearchQuery}
							oninput={loadKnowledgeBase}
							placeholder="Suche in Hxxx / Ixxx / Blindspots..."
							class="w-full sm:w-auto sm:flex-1 md:flex-initial rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 sm:py-1.5 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none md:w-56"
						/>
						<button
							type="button"
							onclick={() => (mobileKbFiltersOpen = !mobileKbFiltersOpen)}
							class="md:hidden flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-800 transition"
						>
							<Filter class="h-3.5 w-3.5 text-sky-400" />
							<span>Filter</span>
							{#if activeKbFilterCount > 0}
								<span class="rounded-full bg-sky-600 px-1.5 py-0.5 text-[10px] font-bold text-white leading-none">
									{activeKbFilterCount}
								</span>
							{/if}
							{#if mobileKbFiltersOpen}
								<ChevronUp class="h-3.5 w-3.5 text-slate-400" />
							{:else}
								<ChevronDown class="h-3.5 w-3.5 text-slate-400" />
							{/if}
						</button>
						<select
							bind:value={kbSelectedStrategy}
							onchange={loadKnowledgeBase}
							class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
						>
							<option value="all">Alle Strategien</option>
							{#each kbStrategies as st}
								<option value={st.slug}>{st.label} ({st.slug})</option>
							{/each}
						</select>
						<select
							bind:value={kbSelectedCategory}
							onchange={loadKnowledgeBase}
							class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
						>
							<option value="all">Hypotheses & Insights</option>
							<option value="hypotheses">Nur Hypotheses (Hxxx)</option>
							<option value="insights">Nur Insights (Ixxx)</option>
						</select>
						<select
							bind:value={kbSelectedBucket}
							onchange={loadKnowledgeBase}
							class="{mobileKbFiltersOpen ? 'block' : 'hidden md:block'} w-full sm:w-auto rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 sm:py-1.5 text-xs text-white"
						>
							<option value="all">Alle Prioritäts-Stufen</option>
							<option value="CONTRADICTED">CONTRADICTED (Dead-Ends)</option>
							<option value="OPEN">OPEN (Blindspots / Offene Fragen)</option>
							<option value="SUPPORTED">SUPPORTED (Im Scope gestützt)</option>
							<option value="GUARDRAIL">GUARDRAIL (Warnregel)</option>
							<option value="RULE">RULE (Destillierte Regel)</option>
						</select>
						<button
							type="button"
							onclick={() => startCreateKnowledgeEntry('hypotheses')}
							class="flex items-center gap-1 rounded-lg bg-sky-600 hover:bg-sky-500 px-3 py-1.5 text-xs font-semibold text-white transition"
						>
							<Plus class="h-3.5 w-3.5" />
							<span>Neue Akte / Regel</span>
						</button>
						<button
							type="button"
							onclick={loadKnowledgeBase}
							class="flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-2 sm:py-1.5 text-xs text-slate-200 hover:bg-slate-700"
						>
							<RefreshCw class="h-3.5 w-3.5 {isKbLoading ? 'animate-spin text-sky-400' : ''}" />
							<span>Sync</span>
						</button>
					</div>
				</div>

				<!-- 8 Domain Filter Pills -->
				<div class="{mobileKbFiltersOpen ? 'flex' : 'hidden md:flex'} flex-wrap items-center gap-1.5 bg-slate-900/70 border border-slate-800 rounded-xl p-2">
					<button
						type="button"
						onclick={() => { kbSelectedDomain = 'all'; loadKnowledgeBase(); }}
						class="rounded-lg px-2.5 py-1.5 sm:py-1 text-[11px] font-semibold transition {kbSelectedDomain === 'all' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white hover:bg-slate-800'}"
					>
						Alle 8 Domänen
					</button>
					{#each kbDomains as dom}
						<button
							type="button"
							title={dom.slug}
							onclick={() => { kbSelectedDomain = dom.slug; loadKnowledgeBase(); }}
							class="rounded-lg px-2.5 py-1.5 sm:py-1 text-[11px] font-medium transition {kbSelectedDomain === dom.slug ? 'bg-sky-600 text-white font-semibold' : 'text-slate-400 hover:text-white hover:bg-slate-800'}"
						>
							{formatDomainLabel(dom.slug)}
						</button>
					{/each}
				</div>

				<!-- Main Knowledge Base Split Grid -->
				<div class="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
					<!-- Left Column: Ordered Entries List (Dead-Ends & Open-Loops First) -->
					<div class="lg:col-span-5 flex flex-col gap-2.5 max-h-[75vh] overflow-y-auto pr-1">
						{#each kbEntries as item}
							<button
								type="button"
								onclick={() => selectKnowledgeEntry(item)}
								class="w-full text-left rounded-xl border p-3.5 transition {kbSelectedEntry?.id === item.id ? 'border-sky-500 bg-slate-900 shadow-lg' : 'border-slate-800 bg-slate-900/60 hover:border-slate-700 hover:bg-slate-900/90'}"
							>
								<div class="flex flex-wrap items-center justify-between gap-2 mb-1.5">
									<div class="flex items-center gap-1.5">
										<span class="rounded bg-slate-950 px-2 py-0.5 font-mono text-[11px] font-bold text-sky-400 border border-slate-700">
											{item.id}
										</span>
										{#if item.bucket === 'CONTRADICTED'}
											<span class="rounded bg-rose-500/20 px-2 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-500/40">
												DEAD END / CONTRADICTED
											</span>
										{:else if item.bucket === 'OPEN'}
											<span class="rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-bold text-amber-300 border border-amber-500/40">
												OPEN LOOP / BLINDSPOTS
											</span>
										{:else if item.bucket === 'GUARDRAIL'}
											<span class="rounded bg-rose-500/15 px-2 py-0.5 text-[10px] font-bold text-rose-300 border border-rose-500/30">
												GUARDRAIL
											</span>
										{:else if item.bucket === 'SUPPORTED'}
											<span class="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px] font-bold text-emerald-300 border border-emerald-500/40">
												SUPPORTED IN SCOPE
											</span>
										{:else}
											<span class="rounded bg-sky-500/20 px-2 py-0.5 text-[10px] font-bold text-sky-300 border border-sky-500/40">
												{item.bucket}
											</span>
										{/if}
									</div>
									<span class="text-[10px] font-mono text-slate-400">
										{item.strategy_label || item.strategy}
									</span>
								</div>

								<div class="text-xs font-bold text-white mb-1">{item.title}</div>

								<div class="flex flex-wrap items-center gap-1.5 text-[10px] text-slate-400 mb-2">
									<span title={item.primary_domain} class="rounded bg-slate-950 px-1.5 py-0.5 border border-slate-800 text-slate-300 font-medium">
										{formatDomainLabel(item.primary_domain)}
									</span>
									{#if item.secondary_domains?.length}
										{#each item.secondary_domains as sd}
											<span title={sd} class="rounded bg-slate-950/60 px-1.5 py-0.5 border border-slate-800/60 text-slate-400">
												+{formatDomainLabel(sd)}
											</span>
										{/each}
									{/if}
								</div>

								{#if item.category === 'hypotheses'}
									<div class="flex items-center gap-3 text-[11px] text-slate-300">
										<span class="text-emerald-400 font-semibold">Gestützt: {item.supporting_runs?.length || 0}</span>
										<span class="text-rose-400 font-semibold">Widerlegt: {item.contradicting_runs?.length || 0}</span>
									</div>
									{#if item.failure_reason}
										<div class="mt-1.5 rounded bg-rose-950/50 border border-rose-800/60 p-2 text-[11px] text-rose-200">
											<strong>Dead-End Ursache:</strong> {item.failure_reason}
										</div>
									{:else if item.open_questions?.length}
										<div class="mt-1.5 rounded bg-amber-950/40 border border-amber-800/50 p-2 text-[11px] text-amber-200">
											<strong>Offene Frage:</strong> {item.open_questions[0]}
										</div>
									{/if}
								{:else}
									<div class="text-[11px] text-slate-300">
										Abgeleitet aus: <span class="font-mono text-sky-300">{(item.derived_from || []).join(', ')}</span>
									</div>
									{#if item.boundary_conditions}
										<div class="mt-1.5 rounded bg-slate-950 border border-slate-800 p-2 text-[11px] text-slate-300">
											<strong>Gültigkeitsgrenze:</strong> {item.boundary_conditions}
										</div>
									{/if}
								{/if}
							</button>
						{/each}

						{#if isKbLoading && kbEntries.length === 0}
							<div class="space-y-2.5">
								{#each [1, 2, 3] as _}
									<div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 animate-pulse space-y-2">
										<div class="flex gap-2">
											<div class="h-4 w-16 rounded bg-slate-800"></div>
											<div class="h-4 w-28 rounded bg-slate-800"></div>
										</div>
										<div class="h-3.5 w-4/5 rounded bg-slate-800"></div>
										<div class="h-3 w-1/2 rounded bg-slate-800/70"></div>
									</div>
								{/each}
							</div>
						{:else if kbEntries.length === 0}
							<div class="rounded-xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-500">
								Keine Einträge für diese Filterkombination vorhanden.
							</div>
						{/if}
					</div>

					<!-- Right Column: Dossier & Deep _index.md Inspector -->
					<div class="lg:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5 shadow-xl">
						{#if kbCreateCategory !== null || kbSelectedEntry}
							<div class="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-4 mb-4">
								<div>
									{#if kbCreateCategory !== null}
										<div class="flex flex-wrap items-center gap-2 mb-1.5">
											<span class="rounded bg-emerald-500/20 px-2 py-0.5 font-mono text-xs font-bold text-emerald-300 border border-emerald-500/30">
												NEU (Auto-ID)
											</span>
											<div class="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-[11px]">
												<button
													type="button"
													onclick={() => startCreateKnowledgeEntry('hypotheses')}
													class="rounded px-2.5 py-1 font-medium transition {kbCreateCategory === 'hypotheses' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
												>
													Hypothese (Hxxx)
												</button>
												<button
													type="button"
													onclick={() => startCreateKnowledgeEntry('insights')}
													class="rounded px-2.5 py-1 font-medium transition {kbCreateCategory === 'insights' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-white'}"
												>
													Insight / Regel (Ixxx)
												</button>
											</div>
										</div>
										<h3 class="text-base font-bold text-white">
											{kbCreateCategory === 'hypotheses' ? 'Neue Hypothesen-Akte anlegen' : 'Neues Strategie-Insight / Guardrail anlegen'}
										</h3>
									{:else if kbSelectedEntry}
										<div class="flex items-center gap-2 mb-1">
											<span class="rounded bg-sky-500/20 px-2 py-0.5 font-mono text-xs font-bold text-sky-300 border border-sky-500/30">
												{kbSelectedEntry.id}
											</span>
											<span class="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
												{kbSelectedEntry.file_path}
											</span>
										</div>
										<h3 class="text-base font-bold text-white">{kbSelectedEntry.title}</h3>
									{/if}
								</div>

								<div class="flex flex-wrap items-center gap-2">
									{#if !kbIsEditing}
										<button
											type="button"
											onclick={startEditKnowledgeEntry}
											class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition"
										>
											<Sliders class="w-3.5 h-3.5 text-amber-400" />
											Bearbeiten
										</button>
									{:else}
										<button
											type="button"
											onclick={cancelEditKnowledgeEntry}
											disabled={kbEditSaving}
											class="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-700 transition disabled:opacity-50"
										>
											<X class="w-3.5 h-3.5" />
											Abbrechen
										</button>
									{/if}
									{#if kbCreateCategory === null && kbSelectedEntry}
										<button
											type="button"
											onclick={deleteKnowledgeEntry}
											disabled={kbEditDeleting || kbEditSaving}
											class="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-900/60 transition disabled:opacity-50"
										>
											<Trash2 class="w-3.5 h-3.5" />
											{kbEditDeleting ? 'Löscht...' : 'Löschen'}
										</button>
										<button
											type="button"
											onclick={() => (kbShowRawIndex = !kbShowRawIndex)}
											class="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-sky-300 hover:bg-slate-700 transition"
										>
											{kbShowRawIndex ? 'Dossier-Ansicht zeigen' : 'Generierte _index.md prüfen'}
										</button>
									{/if}
								</div>
							</div>

							{#if kbActionError}
								<div class="mb-4 flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3.5 py-2.5 text-xs text-rose-200">
									<CircleAlert class="w-4 h-4 shrink-0 text-rose-400" />
									<span>{kbActionError}</span>
								</div>
							{/if}

							{#if kbShowRawIndex && kbSelectedEntry}
								<div class="space-y-2">
									<div class="text-xs font-semibold text-slate-400">
										Deterministisch aus dem YAML-Frontmatter generierte <code class="text-sky-300">_index.md</code> (Single Source of Truth):
									</div>
									<pre class="rounded-lg border border-slate-800 bg-slate-950 p-4 font-mono text-xs text-slate-200 overflow-x-auto whitespace-pre-wrap">{kbSelectedEntry.domain_index_markdown || kbDomainIndexMd || 'Wähle einen Eintrag oder eine Domäne.'}</pre>
								</div>
							{:else if kbIsEditing}
								<div class="space-y-4">
									<div class="grid grid-cols-1 sm:grid-cols-2 gap-3 rounded-lg border border-slate-800 bg-slate-950/80 p-4 text-xs">
										<div class="sm:col-span-2">
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-title">Titel</label>
											<input
												id="kb-edit-title"
												type="text"
												bind:value={kbEditForm.title}
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
											/>
										</div>
										<div>
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-strategy">Strategie</label>
											<select
												id="kb-edit-strategy"
												bind:value={kbEditForm.strategy}
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
											>
												{#each kbStrategies as strat}
													<option value={strat.slug}>{strat.label}</option>
												{/each}
											</select>
										</div>
										<div>
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-domain">Primär-Domäne</label>
											<select
												id="kb-edit-domain"
												bind:value={kbEditForm.primary_domain}
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
											>
												{#each kbDomains as dom}
													<option value={dom.slug}>{dom.label}</option>
												{/each}
											</select>
										</div>
										<div>
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-scope">Getesteter Scope</label>
											<input
												id="kb-edit-scope"
												type="text"
												bind:value={kbEditForm.tested_scope}
												placeholder="z.B. SPX 2022-2025, 45 DTE"
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
											/>
										</div>
										<div>
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-sec-domains">Sekundär-Domänen (Komma-getrennt)</label>
											<input
												id="kb-edit-sec-domains"
												type="text"
												bind:value={kbEditForm.secondary_domains}
												placeholder="02_entry_and_filters, 04_sizing_and_risk"
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
											/>
										</div>
										<div class="sm:col-span-2">
											<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-rel-strats">Verwandte Strategien (Komma-getrennt)</label>
											<input
												id="kb-edit-rel-strats"
												type="text"
												bind:value={kbEditForm.related_strategies}
												placeholder="put_credit_spread, short_strangle"
												class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
											/>
										</div>

										{#if (kbCreateCategory ?? kbSelectedEntry?.category) === 'hypotheses'}
											<div class="sm:col-span-2">
												<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-finding">Kernaussage (Key Finding)</label>
												<input
													id="kb-edit-finding"
													type="text"
													bind:value={kbEditForm.key_finding}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div class="sm:col-span-2">
												<label class="block text-[10px] uppercase font-bold text-rose-300 mb-1" for="kb-edit-failure">Dead-End / Falsifikations-Grund (leer lassen = nicht widerlegt)</label>
												<input
													id="kb-edit-failure"
													type="text"
													bind:value={kbEditForm.failure_reason}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div>
												<label class="block text-[10px] uppercase font-bold text-emerald-400 mb-1" for="kb-edit-sup-runs">Stützende Run-IDs (Komma-getrennt)</label>
												<input
													id="kb-edit-sup-runs"
													type="text"
													bind:value={kbEditForm.supporting_runs}
													placeholder="101, 102"
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div>
												<label class="block text-[10px] uppercase font-bold text-rose-400 mb-1" for="kb-edit-con-runs">Widerlegende Run-IDs (Komma-getrennt)</label>
												<input
													id="kb-edit-con-runs"
													type="text"
													bind:value={kbEditForm.contradicting_runs}
													placeholder="103"
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div>
												<label class="block text-[10px] uppercase font-bold text-amber-300 mb-1" for="kb-edit-blindspots">Ungetestete Blindspots (1 pro Zeile)</label>
												<textarea
													id="kb-edit-blindspots"
													rows="3"
													bind:value={kbEditForm.untested_blindspots}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												></textarea>
											</div>
											<div>
												<label class="block text-[10px] uppercase font-bold text-sky-300 mb-1" for="kb-edit-questions">Offene Forschungsfragen (1 pro Zeile)</label>
												<textarea
													id="kb-edit-questions"
													rows="3"
													bind:value={kbEditForm.open_questions}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												></textarea>
											</div>
										{:else}
											<div>
												<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-insight-type">Insight-Typ</label>
												<select
													id="kb-edit-insight-type"
													bind:value={kbEditForm.insight_type}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												>
													<option value="RULE">RULE</option>
													<option value="GUARDRAIL">GUARDRAIL</option>
													<option value="PLAYBOOK">PLAYBOOK</option>
													<option value="REGIME_CONDITION">REGIME_CONDITION</option>
													{#if kbEditForm.insight_type === 'ANTI_RULE'}
														<option value="ANTI_RULE">ANTI_RULE (Legacy)</option>
													{/if}
												</select>
											</div>
											<div>
												<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-sup-count">Stützende Runs (Anzahl)</label>
												<input
													id="kb-edit-sup-count"
													type="number"
													min="0"
													bind:value={kbEditForm.supporting_runs_count}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div class="sm:col-span-2">
												<label class="block text-[10px] uppercase font-bold text-slate-400 mb-1" for="kb-edit-derived">Abgeleitet aus Hypothesen (Komma-getrennt)</label>
												<input
													id="kb-edit-derived"
													type="text"
													bind:value={kbEditForm.derived_from}
													placeholder="H001, H002"
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
											<div class="sm:col-span-2">
												<label class="block text-[10px] uppercase font-bold text-amber-300 mb-1" for="kb-edit-boundary">Gültigkeitsgrenzen (Boundary Conditions)</label>
												<input
													id="kb-edit-boundary"
													type="text"
													bind:value={kbEditForm.boundary_conditions}
													class="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-sky-500 focus:outline-none"
												/>
											</div>
										{/if}
									</div>

									<div class="rounded-lg border border-slate-800 bg-slate-950 p-4">
										<label class="block text-[10px] uppercase font-bold text-slate-400 mb-2" for="kb-edit-body">Markdown Dossier-Inhalt</label>
										<textarea
											id="kb-edit-body"
											rows="12"
											bind:value={kbEditForm.body}
											class="w-full rounded-lg border border-slate-700 bg-slate-900 p-3 font-mono text-xs text-slate-100 leading-relaxed focus:border-sky-500 focus:outline-none"
										></textarea>
									</div>

									<div class="flex items-center justify-end gap-2">
										<button
											type="button"
											onclick={cancelEditKnowledgeEntry}
											disabled={kbEditSaving}
											class="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-300 hover:bg-slate-700 transition disabled:opacity-50"
										>
											Abbrechen
										</button>
										<button
											type="button"
											onclick={saveKnowledgeEntry}
											disabled={kbEditSaving}
											class="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 transition disabled:opacity-50"
										>
											<Save class="w-3.5 h-3.5" />
											{kbEditSaving ? 'Speichert...' : kbCreateCategory ? 'Erstellen & Indizieren' : 'Änderungen speichern'}
										</button>
									</div>
								</div>
							{:else if kbSelectedEntry}
								<!-- YAML Frontmatter Facts Grid -->
								<div class="grid grid-cols-1 sm:grid-cols-2 gap-3 rounded-lg border border-slate-800 bg-slate-950/80 p-3.5 mb-4 text-xs">
									<div>
										<span class="text-[10px] uppercase text-slate-400 block">Strategie & Primär-Domäne</span>
										<span class="font-semibold text-white">{kbSelectedEntry.strategy_label || kbSelectedEntry.strategy}</span>
										<span class="font-mono text-sky-400 block">{kbSelectedEntry.primary_domain}</span>
									</div>
									<div>
										<span class="text-[10px] uppercase text-slate-400 block">Getesteter Scope</span>
										<span class="font-medium text-slate-200">{kbSelectedEntry.tested_scope || 'Nicht spezifiziert'}</span>
									</div>

									{#if kbSelectedEntry.category === 'hypotheses'}
										<div>
											<span class="text-[10px] uppercase text-slate-400 block">Empirische Run-Bilanz</span>
											<span class="text-emerald-400 font-semibold">
												Gestützt durch Runs: {(kbSelectedEntry.supporting_runs || []).join(', ') || 'Keine'}
											</span>
											<span class="text-rose-400 font-semibold block">
												Widerlegt durch Runs: {(kbSelectedEntry.contradicting_runs || []).join(', ') || 'Keine'}
											</span>
										</div>
										<div>
											<span class="text-[10px] uppercase text-slate-400 block">Sekundär-Domänen & Querverweise</span>
											<span class="font-mono text-slate-300">
												{(kbSelectedEntry.secondary_domains || []).join(', ') || 'Keine'}
											</span>
										</div>
									{:else}
										<div>
											<span class="text-[10px] uppercase text-slate-400 block">Abgeleitet aus Hypothesen (derived_from)</span>
											<div class="flex flex-wrap gap-1 mt-1">
												{#each kbSelectedEntry.derived_from || [] as hid}
													<button
														type="button"
														onclick={() => openKnowledgeEntry(hid)}
														class="rounded bg-sky-500/20 border border-sky-500/40 px-2 py-0.5 font-mono text-[11px] font-bold text-sky-300 hover:bg-sky-500/30"
													>
														{hid}
													</button>
												{/each}
											</div>
										</div>
										<div>
											<span class="text-[10px] uppercase text-slate-400 block">Gültigkeitsgrenzen (Boundary Conditions)</span>
											<span class="text-amber-300">{kbSelectedEntry.boundary_conditions || '-'}</span>
										</div>
									{/if}
								</div>

								{#if kbSelectedEntry.failure_reason}
									<div class="rounded-lg border border-rose-500/40 bg-rose-950/40 p-3.5 mb-4 text-xs text-rose-200">
										<div class="font-bold text-rose-300 mb-1">Dead-End / Falsifikations-Grund (Nicht wiederholen!):</div>
										{kbSelectedEntry.failure_reason}
									</div>
								{/if}

								{#if kbSelectedEntry.untested_blindspots?.length}
									<div class="rounded-lg border border-amber-500/30 bg-amber-950/30 p-3.5 mb-4 text-xs">
										<div class="font-bold text-amber-300 mb-1">Ungetestete Blindspots & Grenzen:</div>
										<ul class="list-disc list-inside space-y-1 text-amber-100">
											{#each kbSelectedEntry.untested_blindspots as bs}
												<li>{bs}</li>
											{/each}
										</ul>
									</div>
								{/if}

								{#if kbSelectedEntry.open_questions?.length}
									<div class="rounded-lg border border-sky-500/30 bg-sky-950/30 p-3.5 mb-4 text-xs">
										<div class="font-bold text-sky-300 mb-1">Offene Forschungsfragen für Folge-Sessions:</div>
										<ul class="list-disc list-inside space-y-1 text-sky-100">
											{#each kbSelectedEntry.open_questions as oq}
												<li>{oq}</li>
											{/each}
										</ul>
									</div>
								{/if}

								<div class="rounded-lg border border-slate-800 bg-slate-950 p-4">
									<div class="text-[10px] uppercase font-bold text-slate-400 mb-2">Markdown Dossier-Inhalt</div>
									<pre class="font-sans text-xs text-slate-200 whitespace-pre-wrap leading-relaxed">{kbSelectedEntry.body}</pre>
								</div>
							{/if}
						{:else}
							<div class="p-12 text-center text-xs text-slate-500">
								Wähle links eine Hypothesen-Akte oder ein Insight aus, um alle Frontmatter-Evidenzen, Blindspots und das generierte Index-Dokument einzusehen.
							</div>
						{/if}
					</div>
				</div>
			</div>
		{:else if activeTab === 'data'}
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
								bind:value={dataSymbol}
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
					<!-- Parquet Files -->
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

					<!-- Option Rows -->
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

					<!-- Date Coverage -->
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

					<!-- ThetaData Integration -->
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
							<!-- Data Type Distinction Selector -->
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


					<!-- Drag & Drop Area -->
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

					<!-- Upload Feedback Alert -->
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
		{/if}

		{#if isSaveModalOpen}
			<div class="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
				<div class="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
					<div class="flex items-center justify-between pb-3 border-b border-slate-800">
						<div class="flex items-center gap-2">
							<Bookmark class="h-5 w-5 text-sky-400" />
							<h3 class="text-sm font-bold text-white">Strategie speichern</h3>
						</div>
						<button onclick={() => (isSaveModalOpen = false)} class="text-slate-400 hover:text-white">
							<X class="h-4 w-4" />
						</button>
					</div>
					<form onsubmit={(e) => { e.preventDefault(); saveCurrentStrategy(); }} class="mt-4 space-y-4">
						<div>
							<label class="block text-xs font-medium text-slate-300 mb-1" for="strategy-name-input">
								Name der Strategie:
							</label>
							<input
								id="strategy-name-input"
								type="text"
								bind:value={newStrategyName}
								placeholder="z.B. Credit Spreads 20 13 mit roll"
								class="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-sky-500 focus:outline-none"
							/>
						</div>

						{#if savedStrategies[newStrategyName.trim()]}
							<p class="text-[11px] text-amber-400 bg-amber-500/10 border border-amber-500/20 rounded-lg p-2.5">
								⚠️ Eine Strategie mit diesem Namen existiert bereits. Beim Speichern wird sie überschrieben.
							</p>
						{/if}

						<div class="flex justify-end gap-2 pt-2">
							<button
								type="button"
								onclick={() => (isSaveModalOpen = false)}
								class="rounded-lg border border-slate-700 px-3.5 py-1.5 text-xs font-semibold text-slate-300 hover:bg-slate-800"
							>
								Abbrechen
							</button>
							<button
								type="submit"
								disabled={!newStrategyName.trim() || isSavingStrategy}
								class="flex items-center gap-1.5 rounded-lg bg-sky-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-sky-500 disabled:opacity-50 transition"
							>
								<Save class="h-3.5 w-3.5" />
								<span>{isSavingStrategy ? 'Speichere...' : 'Speichern'}</span>
							</button>
						</div>
					</form>
				</div>
			</div>
		{/if}
	</main>
</div>

