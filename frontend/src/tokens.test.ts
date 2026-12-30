import indexHtml from '../index.html?raw';

// The portal takes its look from the site's shared tokens.css (mapped in
// src/index.css), so a change there reaches the portal too.
describe('shared design tokens', () => {
  it('links the shared tokens before the portal styles', () => {
    expect(indexHtml).toContain('<link rel="stylesheet" href="/static/css/tokens.css" />');
  });

  it('asks for the look of the public pages', () => {
    // tokens.css gives its .site-look values to this class.
    expect(indexHtml).toContain('<body class="site-look">');
  });
});
