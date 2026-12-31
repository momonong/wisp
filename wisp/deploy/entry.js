'use strict'
const button = document.getElementById('enter')
const message = document.getElementById('state')
const next = new URL(location.href).searchParams.get('next')
const signedOut = document.cookie.split(';').some(item => item.trim() === '__Host-wisp_signed_out=1')

// A deep link can restore a chat, never select another host or an auth/API route.
function destination(path) {
  const home = '/wisp/'
  if (!path || !path.startsWith(home) || /[\\\x00-\x1f\x7f]/.test(path)) return home
  const url = new URL(path, location.origin)
  if (url.origin !== location.origin || !url.pathname.startsWith(home) ||
      /^\/wisp\/(api|login|auth|entry\.js)(\/|$)/i.test(url.pathname) ||
      /%|\/\//.test(url.pathname)) return home
  return url.pathname + url.search + (url.hash || location.hash)
}

async function enter() {
  if (button.disabled) return
  button.disabled = true
  message.textContent = '正在開啟工作區…'
  try {
    const result = await fetch('/wisp/auth/entry', {
      method: 'POST', headers: {'X-Wisp-Enter': '1'}, redirect: 'error', cache: 'no-store'
    })
    if (result.status !== 204) throw new Error()
    // Check the cookie actually stuck before navigating. Blocked cookies must not cause a login loop.
    const me = await fetch('/wisp/api/auth/me', {redirect: 'error', cache: 'no-store'})
    if (!me.ok || (await me.json()).user_id !== 'morris') throw new Error()
    document.cookie = '__Host-wisp_signed_out=; Path=/; Secure; SameSite=Lax; Max-Age=0'
    location.replace(destination(next))
  } catch {
    message.textContent = '工作區登入未完成。請確認瀏覽器允許這個網站使用 Cookie，再試一次。'
    document.getElementById('manual').hidden = false
    button.textContent = '再試一次'
    button.disabled = false
    button.hidden = false
  }
}

button.addEventListener('click', enter)
if (next && !signedOut) enter()
else {
  if (signedOut) message.textContent = '已登出工作區。瀏覽器可能仍記得網站帳密。'
  button.hidden = false
}
