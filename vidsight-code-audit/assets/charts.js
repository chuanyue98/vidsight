(function() {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();
  var bg2 = style.getPropertyValue('--bg2').trim();

  // --- Chart: Issue Distribution by Priority ---
  var chart1 = echarts.init(document.getElementById('chart-priority'), null, { renderer: 'svg' });
  chart1.setOption({
    animation: false,
    tooltip: { trigger: 'item', appendToBody: true },
    legend: { bottom: 0, textStyle: { color: muted } },
    series: [{
      type: 'pie',
      radius: ['40%', '70%'],
      center: ['50%', '45%'],
      label: { color: ink, fontSize: 13 },
      data: [
        { value: 5, name: 'P0 安全 (已修复)', itemStyle: { color: accent } },
        { value: 36, name: 'P1 高优先级', itemStyle: { color: accent2 } },
        { value: 41, name: 'P2 中优先级', itemStyle: { color: muted } },
      ]
    }]
  });
  window.addEventListener('resize', function() { chart1.resize(); });

  // --- Chart: Issues by Category ---
  var chart2 = echarts.init(document.getElementById('chart-category'), null, { renderer: 'svg' });
  chart2.setOption({
    animation: false,
    tooltip: { trigger: 'axis', appendToBody: true, axisPointer: { type: 'shadow' } },
    grid: { left: 100, right: 30, top: 20, bottom: 30 },
    xAxis: { type: 'value', axisLabel: { color: muted }, splitLine: { lineStyle: { color: rule } } },
    yAxis: {
      type: 'category',
      data: ['安全', '数据一致性', '错误处理', '输入验证', '性能', '代码质量', '状态管理', '测试覆盖'],
      axisLabel: { color: ink, fontSize: 12 },
      axisLine: { lineStyle: { color: rule } }
    },
    series: [{
      type: 'bar',
      data: [
        { value: 6, itemStyle: { color: accent } },
        { value: 4, itemStyle: { color: accent } },
        { value: 6, itemStyle: { color: accent2 } },
        { value: 5, itemStyle: { color: accent2 } },
        { value: 4, itemStyle: { color: muted } },
        { value: 8, itemStyle: { color: muted } },
        { value: 4, itemStyle: { color: accent2 } },
        { value: 5, itemStyle: { color: accent2 } },
      ],
      label: { show: true, position: 'right', color: ink }
    }]
  });
  window.addEventListener('resize', function() { chart2.resize(); });

  // --- Chart: Fix Progress ---
  var chart3 = echarts.init(document.getElementById('chart-progress'), null, { renderer: 'svg' });
  chart3.setOption({
    animation: false,
    tooltip: { trigger: 'item', appendToBody: true },
    series: [{
      type: 'gauge',
      startAngle: 90,
      endAngle: -270,
      pointer: { show: false },
      progress: {
        show: true,
        overlap: false,
        roundCap: true,
        clip: false,
        itemStyle: { color: accent }
      },
      axisLine: { lineStyle: { width: 20, color: [[1, bg2]] } },
      splitLine: { show: false },
      axisTick: { show: false },
      axisLabel: { show: false },
      data: [{ value: 5, name: 'P0 已修复' }],
      title: { offsetCenter: [0, -10], fontSize: 14, color: muted },
      detail: {
        offsetCenter: [0, 30],
        fontSize: 28,
        color: accent,
        formatter: '{value}/5'
      }
    }]
  });
  window.addEventListener('resize', function() { chart3.resize(); });
})();
