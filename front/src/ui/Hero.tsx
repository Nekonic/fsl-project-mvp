import type { ComponentChildren } from "preact";
import { HeroArt } from "./Icon";

export interface HeroFact {
  label: ComponentChildren;
  value: ComponentChildren;
  mono?: boolean;
}

export interface HeroProps {
  title: ComponentChildren;
  badge?: ComponentChildren;
  facts?: HeroFact[];
  lead?: ComponentChildren[];
  art?: boolean;
  actions?: ComponentChildren;
}

export function Hero({ title, badge, facts = [], lead = [], art, actions }: HeroProps) {
  return (
    <header class="hero">
      <div class="page-wrap hero-inner">
        <div class="hero-main">
          <div class="hero-text">
            {badge ? <div class="hero-titled"><h1 class="hero-title">{title}</h1>{badge}</div> : <h1 class="hero-title">{title}</h1>}
            {lead.map((line, index) => <p class="hero-lead" key={index}>{line}</p>)}
          </div>
        </div>
        {facts.length > 0 && (
          <dl class="hero-facts">
            {facts.map((fact, index) => (
              <div class="hero-fact" key={index}>
                <dt class="label">{fact.label}</dt>
                <dd class={fact.mono ? "hero-fact-value is-mono" : "hero-fact-value"}>{fact.value}</dd>
              </div>
            ))}
          </dl>
        )}
        {art && <HeroArt />}
        {actions && <div class="hero-actions">{actions}</div>}
      </div>
    </header>
  );
}
