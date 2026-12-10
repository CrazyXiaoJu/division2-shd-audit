(function (root, factory) {
    if (typeof module === 'object' && module.exports) {
        module.exports = factory();
    } else {
        root.SHD_AGENT_CARD = factory();
    }
}(typeof self !== 'undefined' ? self : this, function () {
    'use strict';

    function clamp0100(val) {
        if (val === null || val === undefined || val === '') return 0;
        const n = Number(val);
        if (!Number.isFinite(n)) return 0;
        return Math.max(0, Math.min(100, Math.round(n)));
    }

    function safeNum(val, fallback) {
        const n = Number(val);
        return Number.isFinite(n) ? n : (fallback || 0);
    }

    function fmtInt(val) {
        return Math.round(Math.max(0, safeNum(val, 0))).toLocaleString('en-US');
    }

    function normalizeReportMode(mode) {
        return mode === 'agent_card' ? 'agent_card' : 'full';
    }

    function sortTitlesCustomFirst(styleTags) {
        if (!Array.isArray(styleTags)) return [];
        const custom = [];
        const regular = [];
        for (let i = 0; i < styleTags.length; i++) {
            const t = styleTags[i];
            if (!t) continue;
            if (t.is_custom) custom.push(t);
            else regular.push(t);
        }
        return custom.concat(regular);
    }

    function selectCareerHighlights(player, isEn) {
        const p = player || {};
        const en = Boolean(isEn);

        // 1. 固定第一格：最常清剿派系
        const factions = [
            { key: 'black_tusk', kills: Math.max(0, safeNum(p.black_tusk_kills, 0)), zh: '黑色獠牙', en: 'Black Tusk' },
            { key: 'true_sons', kills: Math.max(0, safeNum(p.true_sons_kills, 0)), zh: '真實之子', en: 'True Sons' },
            { key: 'outcasts', kills: Math.max(0, safeNum(p.outcasts_kills, 0)), zh: '流亡者', en: 'Outcasts' },
            { key: 'hyenas', kills: Math.max(0, safeNum(p.hyenas_kills, 0)), zh: '鬣狗', en: 'Hyenas' },
        ];
        let topFaction = factions[0];
        for (let i = 1; i < factions.length; i++) {
            if (factions[i].kills > topFaction.kills) {
                topFaction = factions[i];
            }
        }
        const slot1 = topFaction.kills > 0
            ? {
                key: 'top_faction',
                label: en ? 'Top Faction Cleared' : '最常清剿派系',
                value: en ? topFaction.en : topFaction.zh,
                sub: en ? `${fmtInt(topFaction.kills)} Kills` : `${fmtInt(topFaction.kills)} 擊殺`,
                isFallback: false,
            }
            : {
                key: 'top_faction',
                label: en ? 'Top Faction Cleared' : '最常清剿派系',
                value: en ? 'No Records' : '尚無紀錄',
                sub: en ? '0 Kills' : '0 擊殺',
                isFallback: true,
            };

        // 2. 第 2、3 格：依玩家實際數據自動挑選最突出的 2 項非零亮點
        const rogueKills = Math.max(0, safeNum(p.rogue_kills, 0));
        const pvpKills = Math.max(0, safeNum(p.pvp_kills, 0));
        const dzHours = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const skillKills = Math.max(0, safeNum(p.skill_kills, 0));
        const statusKills = Math.max(0, safeNum(p.burn_kills, 0))
            + Math.max(0, safeNum(p.bleed_kills, 0))
            + Math.max(0, safeNum(p.shock_kills, 0))
            + Math.max(0, safeNum(p.ensnare_kills, 0));
        const techTotal = skillKills + statusKills;
        const hsKills = Math.max(0, safeNum(p.headshot_kills, 0));
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const hskRatio = npcKills > 0 ? (hsKills / npcKills) * 100 : 0;
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const bountiesPh = Math.max(0, safeNum(p.bounties_per_hour, 0));
        const totalH = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const lootRatio = npcKills > 0 ? (loot / npcKills) * 100 : 0;
        const lootPh = totalH > 0 ? (loot / totalH) : Math.max(0, safeNum(p.items_looted_per_hour, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));
        const gearScore = Math.max(0, safeNum(p.latest_gearscore, 0));

        const candidates = [];

        if (rogueKills > 0 || pvpKills > 0 || dzHours >= 1) {
            const dzScore = Math.min(100, (rogueKills / 150) * 45 + (pvpKills / 250) * 25 + (dzHours / 100) * 30);
            if (rogueKills > 0) {
                candidates.push({
                    key: 'dz_rogue',
                    score: dzScore,
                    label: en ? 'Rogue Agent Kills' : '叛變特工擊殺',
                    value: fmtInt(rogueKills),
                    sub: en ? `DZ ${dzHours.toFixed(1)}h · PvP ${fmtInt(pvpKills)}` : `暗區 ${dzHours.toFixed(1)}h · PvP ${fmtInt(pvpKills)}`,
                    isFallback: false,
                });
            } else {
                candidates.push({
                    key: 'dz_rogue',
                    score: dzScore,
                    label: en ? 'Dark Zone Ops' : '暗區實戰時數',
                    value: `${dzHours.toFixed(1)}h`,
                    sub: en ? `PvP ${fmtInt(pvpKills)} Kills` : `PvP ${fmtInt(pvpKills)} 擊殺`,
                    isFallback: false,
                });
            }
        }

        if (techTotal > 0) {
            const techScore = Math.min(100, (skillKills / 20000) * 60 + (statusKills / 8000) * 40);
            candidates.push({
                key: 'skill_status',
                score: techScore,
                label: skillKills >= statusKills
                    ? (en ? 'Skill & Status Kills' : '技能與異常擊殺')
                    : (en ? 'Status Effect Kills' : '異常狀態擊殺'),
                value: fmtInt(techTotal),
                sub: en
                    ? `Skill ${fmtInt(skillKills)} · Status ${fmtInt(statusKills)}`
                    : `技能 ${fmtInt(skillKills)} · 異常 ${fmtInt(statusKills)}`,
                isFallback: false,
            });
        }

        if (hsKills > 0) {
            const hsScore = Math.min(100, (hsKills / 25000) * 60 + (hskRatio / 45) * 40);
            candidates.push({
                key: 'headshot_kills',
                score: hsScore,
                label: en ? 'Headshot Kills' : '爆頭擊殺紀錄',
                value: fmtInt(hsKills),
                sub: en ? `HS Kill Share ${hskRatio.toFixed(1)}%` : `佔總擊殺 ${hskRatio.toFixed(1)}%`,
                isFallback: false,
            });
        }

        if (bounties > 0) {
            const bScore = Math.min(100, (bounties / 600) * 100);
            candidates.push({
                key: 'bounties',
                score: bScore,
                label: en ? 'Bounties' : '懸賞任務',
                value: en ? `${fmtInt(bounties)} Runs` : `${fmtInt(bounties)} 場`,
                sub: `${bountiesPh.toFixed(2)} /h`,
                isFallback: false,
            });
        }

        if (loot > 0) {
            const lScore = Math.min(100, (loot / 25000) * 100);
            const lootSub = npcKills > 0
                ? (en ? `Loot Ratio ${lootRatio.toFixed(1)}%` : `拾取比 ${lootRatio.toFixed(1)}%`)
                : (en ? `${lootPh.toFixed(1)} /h` : `${lootPh.toFixed(1)} 件/h`);
            candidates.push({
                key: 'loot',
                score: lScore,
                label: en ? 'Items Looted' : '拾取戰利品',
                value: fmtInt(loot),
                sub: lootSub,
                isFallback: false,
            });
        }

        candidates.sort((a, b) => b.score - a.score);
        const picked = candidates.slice(0, 2);

        if (picked.length < 2 && shdLevel > 0) {
            picked.push({
                key: 'agent_level',
                label: en ? 'Agent Level' : '特工等級',
                value: `Lv.${fmtInt(shdLevel)}`,
                sub: gearScore > 0 ? (en ? `Gear Score ${fmtInt(gearScore)}` : `裝備分數 ${fmtInt(gearScore)}`) : (en ? 'Active Dossier' : '現役檔案'),
                isFallback: false,
            });
        }

        while (picked.length < 2) {
            picked.push({
                key: 'no_record',
                label: en ? 'Career Highlight' : '生涯亮點',
                value: en ? 'No Records' : '尚無紀錄',
                sub: '—',
                isFallback: true,
            });
        }

        return [slot1, picked[0], picked[1]];
    }

    function buildAgentCardKpis(player, isEn) {
        const p = player || {};
        const en = Boolean(isEn);
        const totalH = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const dzH = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const pveH = Math.max(0, totalH - dzH);
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));
        const kph = Math.max(0, safeNum(p.kills_per_hour, 0));
        const critRate = Math.max(0, safeNum(p.critical_hit_rate, 0));
        const realHs = Math.max(0, safeNum(p.real_hs_hit_rate, 0));
        const comm = Math.max(0, safeNum(p.commendation_score, 0));
        const exotics = Math.max(0, safeNum(p.crafted_exotics, 0));
        const gearScore = Math.max(0, safeNum(p.latest_gearscore, 0));
        const shdLevel = Math.max(0, safeNum(p.shd_level, 0));

        let commSub;
        if (exotics > 0) {
            commSub = en ? `Exotics Crafted ${fmtInt(exotics)}` : `奇特製作 ${fmtInt(exotics)}`;
        } else if (gearScore > 0) {
            commSub = en ? `Gear Score ${fmtInt(gearScore)}` : `裝備分數 ${fmtInt(gearScore)}`;
        } else {
            commSub = `SHD Lv.${fmtInt(shdLevel)}`;
        }

        return [
            {
                key: 'playtime',
                label: en ? 'Total Playtime' : '總遊玩時數',
                value: `${totalH.toFixed(1)}h`,
                sub: `PvE ${pveH.toFixed(1)}h · DZ ${dzH.toFixed(1)}h`,
            },
            {
                key: 'npc_kills',
                label: en ? 'Total NPC Kills' : 'NPC 總擊殺',
                value: fmtInt(npcKills),
                sub: en ? `${kph.toFixed(1)} /hr` : `${kph.toFixed(1)} 擊殺/h`,
            },
            {
                key: 'crit_rate',
                label: en ? 'Weapon Crit Rate' : '武器暴擊率',
                value: `${critRate.toFixed(1)}%`,
                sub: en ? `HS Rate ${realHs.toFixed(2)}%` : `爆頭率 ${realHs.toFixed(2)}%`,
            },
            {
                key: 'commendation',
                label: en ? 'Commendation' : '功勳分數',
                value: fmtInt(comm),
                sub: commSub,
            },
        ];
    }

    function computeRadarAxes(report, isEn) {
        const rep = report || {};
        const p = rep.player || {};
        const en = Boolean(isEn);
        const playtime = Math.max(0, safeNum(p.total_playtime_hours, 0));
        const npcKills = Math.max(0, safeNum(p.npc_kills, 0));

        // 1. 暴擊輸出：真實暴擊率對照遊戲上限 60%（0–60% -> 0–100，例如 45.5% ≈ 76）
        const critRate = Math.max(0, safeNum(p.critical_hit_rate, 0));
        const critVal = clamp0100((critRate / 60) * 100);

        // 2. 爆頭精準：結合真實爆頭命中率（38% 滿分）與爆頭擊殺佔比（45% 滿分）
        const realHs = Math.max(0, safeNum(p.real_hs_hit_rate, 0));
        const hsKills = Math.max(0, safeNum(p.headshot_kills, 0));
        const hskRatio = npcKills > 0 ? (hsKills / npcKills) * 100 : 0;
        const hsHitScore = Math.min(100, (realHs / 38) * 100);
        const hsKillScore = Math.min(100, (hskRatio / 45) * 100);
        const hsVal = npcKills > 0
            ? clamp0100((hsHitScore * 0.65) + (hsKillScore * 0.35))
            : clamp0100(hsHitScore);

        // 3. 技能異常：(技能擊殺 + 燃燒/流血/電擊/禁錮等異常擊殺) ÷ NPC 總擊殺（50% 佔比滿分）
        const skillKills = Math.max(0, safeNum(p.skill_kills, 0));
        const statusKills = Math.max(0, safeNum(p.burn_kills, 0))
            + Math.max(0, safeNum(p.bleed_kills, 0))
            + Math.max(0, safeNum(p.shock_kills, 0))
            + Math.max(0, safeNum(p.ensnare_kills, 0));
        const techTotal = skillKills + statusKills;
        const techShare = npcKills > 0 ? (techTotal / npcKills) : 0;
        const skillStatusVal = clamp0100((techShare / 0.50) * 100);

        // 4. 清圖效率：每小時 NPC 擊殺數（250/h 以上滿分，例如 151.1/h ≈ 60）
        const kph = Math.max(0, safeNum(p.kills_per_hour, 0));
        const clearVal = clamp0100((kph / 250) * 100);

        // 5. 拾取懸賞：結合「拾取 / NPC 擊殺比」（30% 滿分）與「每小時懸賞完成數」（2.0/h 滿分）
        const loot = Math.max(0, safeNum(p.items_looted, 0));
        const lootRatio = npcKills > 0 ? (loot / npcKills) * 100 : 0;
        const bounties = Math.max(0, safeNum(p.bounties_completed, 0));
        const rawBountiesPh = Math.max(0, safeNum(p.bounties_per_hour, 0));
        const bountiesPh = rawBountiesPh > 0 ? rawBountiesPh : (playtime > 0 ? (bounties / playtime) : 0);
        const lootScore = Math.min(100, (lootRatio / 30) * 100);
        const bountyScore = Math.min(100, (bountiesPh / 2.0) * 100);
        const lootBountyVal = clamp0100((lootScore * 0.60) + (bountyScore * 0.40));

        // 6. 暗區歷練：暗區時數 + PvP 擊殺 + 叛變特工擊殺活躍度
        const dzH = Math.max(0, safeNum(p.dz_playtime_hours, 0));
        const pvpKills = Math.max(0, safeNum(p.pvp_kills, 0));
        const rogueKills = Math.max(0, safeNum(p.rogue_kills, 0));
        const dzPart = dzH > 0 ? (Math.log10(1 + dzH) / Math.log10(1 + 250)) * 45 : 0;
        const pvpPart = pvpKills > 0 ? (Math.log10(1 + pvpKills) / Math.log10(1 + 300)) * 30 : 0;
        const roguePart = rogueKills > 0 ? (Math.log10(1 + rogueKills) / Math.log10(1 + 150)) * 25 : 0;
        const dzVal = clamp0100(dzPart + pvpPart + roguePart);

        return {
            hasPrBaseline: false,
            isLowPlaytime: playtime < 30,
            notice: '',
            axes: [
                { key: 'crit', label: en ? 'CRIT OUTPUT' : '暴擊輸出', value: critVal },
                { key: 'headshot', label: en ? 'HS PRECISION' : '爆頭精準', value: hsVal },
                { key: 'skill_status', label: en ? 'SKILL & STATUS' : '技能異常', value: skillStatusVal },
                { key: 'clear', label: en ? 'CLEAR SPEED' : '清圖效率', value: clearVal },
                { key: 'loot_bounty', label: en ? 'LOOT / BOUNTY' : '拾取懸賞', value: lootBountyVal },
                { key: 'dz', label: en ? 'DARK ZONE' : '暗區歷練', value: dzVal },
            ],
        };
    }

    function buildRadarSvg(axes, opts) {
        const list = Array.isArray(axes) && axes.length === 6 ? axes : [
            { label: 'CRIT', value: 0 },
            { label: 'HS', value: 0 },
            { label: 'SKILL', value: 0 },
            { label: 'CLEAR', value: 0 },
            { label: 'LOOT', value: 0 },
            { label: 'DZ', value: 0 },
        ];
        const o = opts || {};
        const W = safeNum(o.width, 500);
        const H = safeNum(o.height, 440);
        const cx = W / 2;
        const cy = H / 2;
        const maxR = safeNum(o.radius, 160);
        const accent = o.accent || '#FF6B00';
        const fillRgba = o.fillRgba || 'rgba(255, 107, 0, 0.24)';

        const pointAt = function (idx, ratio) {
            const angle = (-Math.PI / 2) + (idx * (Math.PI * 2) / 6);
            const r = maxR * ratio;
            return {
                x: Number((cx + Math.cos(angle) * r).toFixed(2)),
                y: Number((cy + Math.sin(angle) * r).toFixed(2)),
            };
        };

        const rings = [0.25, 0.5, 0.75, 1.0].map(function (ratio) {
            const pts = [];
            for (let i = 0; i < 6; i++) {
                const pt = pointAt(i, ratio);
                pts.push(`${pt.x},${pt.y}`);
            }
            const stroke = ratio === 1.0 ? 'rgba(255,255,255,0.22)' : 'rgba(255,255,255,0.09)';
            return `<polygon points="${pts.join(' ')}" fill="none" stroke="${stroke}" stroke-width="${ratio === 1.0 ? '1.3' : '1'}" />`;
        }).join('');

        const spokes = list.map(function (_, i) {
            const outer = pointAt(i, 1.0);
            return `<line x1="${cx}" y1="${cy}" x2="${outer.x}" y2="${outer.y}" stroke="rgba(255,255,255,0.10)" stroke-width="1" />`;
        }).join('');

        const dataPts = list.map(function (ax, i) {
            const v = clamp0100(ax ? ax.value : 0);
            const ratio = Math.max(0.04, v / 100);
            return pointAt(i, ratio);
        });
        const polyPoints = dataPts.map(function (pt) { return `${pt.x},${pt.y}`; }).join(' ');
        const dots = dataPts.map(function (pt) {
            return `<circle cx="${pt.x}" cy="${pt.y}" r="4.6" fill="${accent}" stroke="#090C10" stroke-width="1.8" />`;
        }).join('');

        const labels = list.map(function (ax, i) {
            const v = clamp0100(ax ? ax.value : 0);
            let lx;
            let ly;
            let anchor = 'middle';
            if (i === 0) {
                lx = cx;
                ly = cy - maxR - 34;
            } else if (i === 3) {
                lx = cx;
                ly = cy + maxR + 22;
            } else {
                const pt = pointAt(i, 1.0);
                const xPad = 8;
                lx = (i === 1 || i === 2) ? Number((pt.x + xPad).toFixed(2)) : Number((pt.x - xPad).toFixed(2));
                ly = Number((pt.y - 4).toFixed(2));
                anchor = (i === 1 || i === 2) ? 'start' : 'end';
            }
            const rawLbl = String(ax && ax.label ? ax.label : '');
            const safeLbl = rawLbl.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            return `<text x="${lx}" y="${ly}" text-anchor="${anchor}" fill="#E2E8F0" font-family="Noto Sans TC, Microsoft JhengHei, sans-serif" font-size="15" font-weight="700">${safeLbl}</text>`
                + `<text x="${lx}" y="${ly + 20}" text-anchor="${anchor}" fill="${accent}" font-family="JetBrains Mono, Consolas, monospace" font-size="18" font-weight="800">${v}</text>`;
        }).join('');

        return `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;max-width:none;display:block;">`
            + rings
            + spokes
            + `<polygon points="${polyPoints}" fill="${fillRgba}" stroke="${accent}" stroke-width="2.6" stroke-linejoin="round" />`
            + dots
            + labels
            + `</svg>`;
    }

    return {
        clamp0100: clamp0100,
        normalizeReportMode: normalizeReportMode,
        sortTitlesCustomFirst: sortTitlesCustomFirst,
        selectCareerHighlights: selectCareerHighlights,
        buildAgentCardKpis: buildAgentCardKpis,
        computeRadarAxes: computeRadarAxes,
        buildRadarSvg: buildRadarSvg,
    };
}));
