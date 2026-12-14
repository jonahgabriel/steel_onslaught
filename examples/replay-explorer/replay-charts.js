/* The match referee publishes complete states at the end of each round. */
(() => {
  "use strict";
  const teams = ["red", "blue"];
  const ns = "http://www.w3.org/2000/svg";

  function element(tag, className, text) {
    const node = document.createElement(tag);
    node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function sample(state) {
    const hull = { red: 0, blue: 0 };
    for (const [tankId, tank] of Object.entries(state.tanks)) {
      const team = tankId.split("-")[0];
      hull[team] += tank.hull;
    }
    return { hull, score: state.scores };
  }

  const roundName = round => round === 0 ? "Opening" : `Round ${round}`;
  const teamName = team => team === "red" ? "Red" : "Blue";

  function chart(root, samples, metric, title, unit, onSeek) {
    const figure = element("figure", "round-chart");
    figure.dataset.metric = metric;
    figure.setAttribute("aria-label", title);
    const caption = element("figcaption", "round-chart__caption");
    caption.append(element("h3", "round-chart__title", title));
    const readouts = new Map();
    for (const team of teams) {
      const label = element("span", "round-chart__readout");
      label.classList.add(`round-chart__readout--${team}`);
      const value = element("strong", "round-chart__value");
      value.dataset.team = team;
      label.append(element("span", "round-chart__swatch"), teamName(team) + " ", value);
      caption.append(label);
      readouts.set(team, value);
    }

    const plot = element("div", "round-chart__plot");
    const graph = element("div", "round-chart__graph");
    const linework = document.createElementNS(ns, "svg");
    linework.setAttribute("viewBox", "0 0 100 100");
    linework.setAttribute("preserveAspectRatio", "none");
    linework.setAttribute("aria-hidden", "true");
    const maximum = Math.max(1, ...samples.flatMap(sample => teams.map(team => sample[metric][team])));
    const x = n => 100 * (n + 0.5) / samples.length;
    const y = value => 88 - 76 * value / maximum;
    function line(d, style) {
      const path = document.createElementNS(ns, "path");
      path.setAttribute("d", d);
      path.setAttribute("class", `round-chart__line round-chart__line--${style}`);
      path.setAttribute("vector-effect", "non-scaling-stroke");
      linework.append(path);
    }
    for (const level of [0, maximum]) {
      const label = element("span", "round-chart__axis", String(level));
      label.style.top = `${y(level)}%`;
      label.setAttribute("aria-hidden", "true");
      plot.append(label);
      line(`M 0 ${y(level)} H 100`, "grid");
    }

    const markers = new Map();
    for (const team of teams) {
      let path = `M ${x(0)} ${y(samples[0][metric][team])}`;
      for (let n = 1; n < samples.length; n++) {
        path += ` H ${x(n)} V ${y(samples[n][metric][team])}`;
      }
      line(path, team);
      const marker = element("i", `round-chart__marker round-chart__marker--${team}`);
      marker.setAttribute("aria-hidden", "true");
      markers.set(team, marker);
    }
    graph.append(linework, ...markers.values());

    const cells = element("div", "round-chart__cells");
    const ticks = element("div", "round-chart__ticks");
    ticks.setAttribute("aria-hidden", "true");
    const buttons = samples.map((sample, round) => {
      const values = sample[metric];
      const label = `${roundName(round)}, Red ${unit} ${values.red}, Blue ${unit} ${values.blue}`;
      const cell = element("button", "round-chart__round");
      cell.type = "button";
      cell.dataset.round = String(round);
      cell.title = label;
      cell.setAttribute("aria-label", label);
      cell.tabIndex = -1;
      cell.addEventListener("click", () => onSeek(round));
      cell.addEventListener("keydown", event => {
        const keys = {
          ArrowLeft: Math.max(0, round - 1),
          ArrowRight: Math.min(samples.length - 1, round + 1),
          Home: 0,
          End: samples.length - 1,
        };
        if (!Object.hasOwn(keys, event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const target = keys[event.key];
        onSeek(target);
        buttons[target].focus();
      });
      cells.append(cell);
      const tick = element("span", "round-chart__tick", round === 0 ? "Start" : String(round));
      ticks.append(tick);
      return cell;
    });
    graph.append(cells);
    plot.append(graph);
    figure.append(caption, plot, ticks);
    root.append(figure);

    let current = -1;
    return round => {
      if (round === current) return;
      const old = buttons[current];
      if (old) {
        old.tabIndex = -1;
        old.setAttribute("aria-pressed", "false");
        ticks.children[current].removeAttribute("data-current");
      } else {
        buttons.forEach(cell => cell.setAttribute("aria-pressed", "false"));
      }
      buttons[round].tabIndex = 0;
      buttons[round].setAttribute("aria-pressed", "true");
      ticks.children[round].setAttribute("data-current", "");
      for (const team of teams) {
        const value = samples[round][metric][team];
        readouts.get(team).textContent = String(value);
        const marker = markers.get(team);
        marker.style.left = `${x(round)}%`;
        marker.style.top = `${y(value)}%`;
      }
      current = round;
    };
  }

  function mount(root, result, onSeek) {
    const samples = [sample(result.initial), ...result.rounds.map(round => sample(round.state))];
    root.replaceChildren();
    root.classList.add("round-charts");
    root.style.setProperty("--round-count", samples.length);
    const head = element("div", "round-charts__head");
    const label = element("span", "round-charts__cursor");
    head.append(element("h2", "", "Match graphs"), label);
    root.append(head);
    const hull = chart(root, samples, "hull", "Squad hull", "hull", onSeek);
    const score = chart(root, samples, "score", "Relay score", "relay points", onSeek);
    const select = round => {
      if (!Number.isInteger(round) || round < 0 || round >= samples.length) return;
      label.textContent = round === 0 ? "Opening" : `End of round ${round}`;
      hull(round);
      score(round);
    };
    select(0);
    return { select };
  }

  window.ReplayCharts = { mount };
})();
