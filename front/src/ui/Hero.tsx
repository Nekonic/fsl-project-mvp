import type { ComponentChildren } from "preact";
import { Icon, type IconName } from "./Icon";

export interface HeroFact {
  label: ComponentChildren;
  value: ComponentChildren;
  mono?: boolean;
}

export interface HeroProps {
  eyebrow?: ComponentChildren;
  title: ComponentChildren;
  badge?: ComponentChildren;
  facts?: HeroFact[];
  lead?: ComponentChildren[];
  icon?: IconName;
  actions?: ComponentChildren;
}

export function Hero({ eyebrow, title, badge, facts = [], lead = [], icon, actions }: HeroProps) {
  return (
    <header class="hero">
      <div class="page-wrap hero-inner">
        <div class="hero-main">
          {icon && <span class="hero-icon"><Icon name={icon} size={38} /></span>}
          <div class="hero-text">
            {eyebrow && <span class="hero-eyebrow">{eyebrow}</span>}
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
        {actions && <div class="hero-actions">{actions}</div>}
      </div>
    </header>
  );
}
