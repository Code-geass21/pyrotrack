import React, { useMemo } from 'react';
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer,
  LineChart, Line, CartesianGrid, PieChart, Pie, Cell, Legend
} from 'recharts';
import { Flame, TrendingDown, Clock, Activity } from 'lucide-react';
import { diffCalendarDays, getTodayIST } from '../utils/dateUtils';

export default function Insights({ entries }) {
  // 1. LIFESPAN BAR CHART (finished cylinders sorted chronologically by start date)
  const lifespanData = useMemo(() => {
    return entries
      .filter(e => e.started && e.finished)
      .sort((a, b) => a.started.localeCompare(b.started))
      .map(e => ({
        name: e.started,
        days: Math.max(0, diffCalendarDays(e.started, e.finished)),
      }));
  }, [entries]);

  // 2. PRICE INFLATION LINE CHART (all ordered cylinders with a recorded cost)
  const inflationData = useMemo(() => {
    return entries
      .filter(e => e.ordered && (e.paid || 0) > 0)
      .sort((a, b) => a.ordered.localeCompare(b.ordered))
      .map(e => ({
        name: e.ordered,
        cost: (e.paid || 0) + (e.commission || 0),
      }));
  }, [entries]);

  // 3. TOP-LEVEL KEY METRICS
  const metrics = useMemo(() => {
    const finishedCylinders = entries.filter(e => e.started && e.finished);
    const receivedCylinders = entries.filter(e => e.ordered && e.received);

    let totalDays = 0;
    let finishedCost = 0;
    let totalLeadTime = 0;

    finishedCylinders.forEach(e => {
      totalDays += Math.max(1, diffCalendarDays(e.started, e.finished));
      finishedCost += (e.paid || 0) + (e.commission || 0);
    });

    receivedCylinders.forEach(e => {
      totalLeadTime += Math.max(0, diffCalendarDays(e.ordered, e.received));
    });

    const allTimeSpend = entries.reduce((sum, e) => sum + (e.paid || 0) + (e.commission || 0), 0);
    const avgUtilization = finishedCylinders.length ? (totalDays / finishedCylinders.length).toFixed(1) : 0;
    const avgCostPerDay = totalDays ? Math.round(finishedCost / totalDays) : 0;
    const avgLeadTime = receivedCylinders.length ? (totalLeadTime / receivedCylinders.length).toFixed(1) : 0;

    return {
      avgUtilization,
      avgCostPerDay,
      avgLeadTime,
      totalCost: allTimeSpend,
      finishedCount: finishedCylinders.length,
      receivedCount: receivedCylinders.length,
    };
  }, [entries]);

  // 4. COST BREAKDOWN (DONUT CHART)
  const costBreakdown = useMemo(() => {
    let paid = 0;
    let commission = 0;
    entries.forEach(e => {
      paid += e.paid || 0;
      commission += e.commission || 0;
    });
    return [
      { name: "Agency Cost", value: paid },
      { name: "Commission/Tip", value: commission },
    ];
  }, [entries]);

  // 5. AUTOMATED INSIGHTS
  const smartInsights = useMemo(() => {
    const finished = entries.filter(e => e.started && e.finished);
    const received = entries.filter(e => e.ordered && e.received);
    const active = entries.find(e => e.started && !e.finished);

    let bestEfficiency = null;
    let worstEfficiency = null;

    finished.forEach(e => {
      const days = Math.max(1, diffCalendarDays(e.started, e.finished));
      const cost = (e.paid || 0) + (e.commission || 0);
      const costPerDay = Math.round(cost / days);

      if (!bestEfficiency || costPerDay < bestEfficiency.costPerDay) {
        bestEfficiency = { date: e.finished, days, cost, costPerDay };
      }
      if (!worstEfficiency || costPerDay > worstEfficiency.costPerDay) {
        worstEfficiency = { date: e.finished, days, cost, costPerDay };
      }
    });

    let slowestDelivery = null;
    received.forEach(e => {
      const days = Math.max(0, diffCalendarDays(e.ordered, e.received));
      if (!slowestDelivery || days > slowestDelivery.days) {
        slowestDelivery = { date: e.ordered, days };
      }
    });

    const activeDays = active ? Math.max(0, diffCalendarDays(active.started, getTodayIST())) : 0;
    return { bestEfficiency, worstEfficiency, slowestDelivery, active, activeDays };
  }, [entries]);

  const PIE_COLORS = ['#00D4FF', '#A855F7'];

  return (
    <div className="mt-8 space-y-8 mb-12">
      {/* 🚀 ROW 1: KEY METRICS SUMMARY CARDS */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div className="bg-slate-900 border border-slate-800 p-6 rounded-xl shadow-2xl">
          <h3 className="text-slate-500 text-[11px] font-bold uppercase tracking-wider mb-2">Avg Utilization</h3>
          <div className="text-4xl font-black text-white">{metrics.avgUtilization} <span className="text-lg font-normal text-slate-500">days</span></div>
          <div className="mt-4 text-[10px] font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 px-2 py-1 rounded inline-block">
            ↑ Based on {metrics.finishedCount} cylinders
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 p-6 rounded-xl shadow-2xl">
          <h3 className="text-slate-500 text-[11px] font-bold uppercase tracking-wider mb-2">Avg Cost / Day</h3>
          <div className="text-4xl font-black text-white">₹{metrics.avgCostPerDay}</div>
          <div className="mt-4 text-[10px] font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 px-2 py-1 rounded inline-block">
            ↑ ₹{metrics.totalCost.toLocaleString()} total spent
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 p-6 rounded-xl shadow-2xl">
          <h3 className="text-slate-500 text-[11px] font-bold uppercase tracking-wider mb-2">Avg Lead Time</h3>
          <div className="text-4xl font-black text-white">{metrics.avgLeadTime} <span className="text-lg font-normal text-slate-500">days</span></div>
          <div className="mt-4 text-[10px] font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 px-2 py-1 rounded inline-block">
            ↑ {metrics.receivedCount} deliveries tracked
          </div>
        </div>
      </div>

      {/* 🚀 ROW 2: LIFESPAN BAR CHART & COST BREAKDOWN DONUT */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 bg-slate-900 p-6 rounded-xl border border-slate-800 shadow-2xl">
          <h2 className="text-[#00D4FF] font-black tracking-widest text-sm mb-6 uppercase">Cylinder Lifespan (Days)</h2>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={lifespanData.slice(-12)}>
                <XAxis dataKey="name" stroke="#475569" fontSize={12} tickMargin={10} />
                <YAxis stroke="#475569" fontSize={12} />
                <Tooltip cursor={{fill: '#1e293b'}} contentStyle={{backgroundColor: '#0f172a', borderColor: '#334155', color: '#fff'}} />
                <Bar dataKey="days" fill="#00D4FF" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-slate-900 p-6 rounded-xl border border-slate-800 shadow-2xl flex flex-col">
          <h2 className="text-[#00D4FF] font-black tracking-widest text-sm mb-2 uppercase">Cost Breakdown</h2>
          <div className="flex-1 min-h-[200px]">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={costBreakdown}
                  cx="50%"
                  cy="50%"
                  innerRadius={60}
                  outerRadius={80}
                  paddingAngle={5}
                  dataKey="value"
                  stroke="none"
                >
                  {costBreakdown.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={PIE_COLORS[index % PIE_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip formatter={(value) => `₹${value}`} contentStyle={{backgroundColor: '#0f172a', borderColor: '#334155', color: '#fff', borderRadius: '8px'}} />
                <Legend verticalAlign="bottom" height={36} iconType="circle" wrapperStyle={{ fontSize: '12px', color: '#94a3b8' }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* 🚀 ROW 3: INFLATION TRACKER */}
      <div className="bg-slate-900 p-6 rounded-xl border border-slate-800 shadow-2xl">
        <h2 className="text-[#00D4FF] font-black tracking-widest text-sm mb-6 uppercase">Price Inflation Tracker (₹)</h2>
        <div className="h-64">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={inflationData.slice(-24)}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
              <XAxis dataKey="name" stroke="#475569" fontSize={12} tickMargin={10} />
              <YAxis stroke="#475569" fontSize={12} domain={['dataMin - 50', 'auto']} />
              <Tooltip contentStyle={{backgroundColor: '#0f172a', borderColor: '#334155', color: '#fff'}} formatter={(value) => [`₹${value}`, 'Cost']} />
              <Line type="monotone" dataKey="cost" stroke="#A855F7" strokeWidth={3} dot={{ fill: '#A855F7', strokeWidth: 2, r: 4 }} activeDot={{ r: 6, fill: '#fff' }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* 🚀 ROW 4: AUTOMATED INSIGHTS */}
      <div>
        <h2 className="text-slate-500 font-bold tracking-widest text-xs mb-4 uppercase ml-2">Automated Insights</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-start gap-4">
            <div className="bg-emerald-500/20 p-3 rounded-lg text-emerald-400"><Flame className="w-5 h-5" /></div>
            <div>
              <h4 className="text-white font-bold text-sm mb-1">Peak Performance</h4>
              <p className="text-slate-400 text-xs leading-relaxed">
                {smartInsights.bestEfficiency
                  ? `Entry finished ${smartInsights.bestEfficiency.date} achieved the highest efficiency at ₹${smartInsights.bestEfficiency.costPerDay}/day (lasted ${smartInsights.bestEfficiency.days} days).`
                  : "Not enough finished data to calculate."}
              </p>
            </div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-start gap-4">
            <div className="bg-red-500/20 p-3 rounded-lg text-red-400"><TrendingDown className="w-5 h-5" /></div>
            <div>
              <h4 className="text-white font-bold text-sm mb-1">Lowest Performer</h4>
              <p className="text-slate-400 text-xs leading-relaxed">
                {smartInsights.worstEfficiency
                  ? `Entry finished ${smartInsights.worstEfficiency.date} was the most expensive at ₹${smartInsights.worstEfficiency.costPerDay}/day (lasted only ${smartInsights.worstEfficiency.days} days).`
                  : "Not enough finished data to calculate."}
              </p>
            </div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-start gap-4">
            <div className="bg-amber-500/20 p-3 rounded-lg text-amber-400"><Clock className="w-5 h-5" /></div>
            <div>
              <h4 className="text-white font-bold text-sm mb-1">Logistics Overview</h4>
              <p className="text-slate-400 text-xs leading-relaxed">
                Average receive time is <strong className="text-[#00D4FF]">{metrics.avgLeadTime} days</strong>.
                {smartInsights.slowestDelivery
                  ? ` Slowest order (${smartInsights.slowestDelivery.date}) took ${smartInsights.slowestDelivery.days} days.`
                  : ""}
              </p>
            </div>
          </div>

          <div className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex items-start gap-4">
            <div className="bg-cyan-500/20 p-3 rounded-lg text-cyan-400"><Activity className="w-5 h-5" /></div>
            <div>
              <h4 className="text-white font-bold text-sm mb-1">Current Status</h4>
              <p className="text-slate-400 text-xs leading-relaxed">
                {smartInsights.active
                  ? `1 cylinder currently active. Started on ${smartInsights.active.started} (${smartInsights.activeDays} days ago).`
                  : "No cylinders currently marked as active."}
              </p>
            </div>
          </div>

        </div>
      </div>

    </div>
  );
}
