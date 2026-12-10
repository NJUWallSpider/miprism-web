"use client";

import { BarChart, LineChart } from "echarts/charts";
import { AriaComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import { init, type ECharts, type EChartsCoreOption, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";

use([LineChart, BarChart, AriaComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent, CanvasRenderer]);

export default function Chart({ label, option, compact = false }: {
  label: string; option: EChartsCoreOption; compact?: boolean;
}) {
  const element = useRef<HTMLDivElement>(null);
  const chart = useRef<ECharts | null>(null);
  useEffect(() => {
    if (!element.current) return;
    const current = init(element.current, undefined, { renderer: "canvas" });
    chart.current = current;
    const resize = new ResizeObserver(() => current.resize());
    resize.observe(element.current);
    return () => {
      resize.disconnect();
      current.dispose();
      chart.current = null;
    };
  }, []);
  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true });
  }, [option]);
  return <div ref={element} className={compact ? "observation-chart compact" : "observation-chart"} role="img" aria-label={label} />;
}
