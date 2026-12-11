// Material ripple: one listener on the tab; any element with class "ripple" gets a wave where it's pressed.
export function rippleHandler(e) {
  const el = e.target.closest('.ripple')
  if (!el || el.disabled) return
  const box = el.getBoundingClientRect()
  const size = Math.max(box.width, box.height) * 2.2
  const wave = document.createElement('span')
  wave.className = 'ripple-wave'
  wave.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - box.left - size / 2}px;top:${e.clientY - box.top - size / 2}px`
  el.appendChild(wave)
  wave.addEventListener('animationend', () => wave.remove())
}
