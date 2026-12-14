import React from 'react'
import { MarketingFooter } from '../components/MarketingContent.jsx'
import ThemeToggle from '../components/ThemeToggle.jsx'
import { LEGAL_UPDATED } from '../seo/pages.js'
import './Landing.css'

export default function LegalPage({ page }) {
  return <div className="landing">
    <a className="skip-link" href="#main-content">Skip to content</a>
    <nav className="lnav" aria-label="Main navigation">
      <a className="lnav-logo" href="/">edaverse</a>
      <div className="lnav-actions"><ThemeToggle /><a className="lnav-cta" href="/?start=1">Get started</a></div>
    </nav>
    <main id="main-content">
      <header className="seo-section feature-intro legal-intro">
        <nav className="breadcrumbs" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true"> / </span><span>{page.label}</span></nav>
        <h1>{page.heading}</h1>
        <p>{page.intro}</p>
        <time className="blog-date" dateTime={LEGAL_UPDATED}>Last updated {new Date(LEGAL_UPDATED + 'T00:00:00').toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' })}</time>
      </header>
      <article className="seo-section feature-article" aria-label={page.label}>
        {page.sections.map(([title, text]) => <section key={title}><h2>{title}</h2><p>{text}</p></section>)}
      </article>
    </main>
    <MarketingFooter />
  </div>
}
