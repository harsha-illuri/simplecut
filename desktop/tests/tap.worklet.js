// Hands the test every sample the film plays.
registerProcessor('tap', class extends AudioWorkletProcessor {
  process([input]) { if (input[0]) this.port.postMessage({ at: currentFrame, x: input[0].slice() }); return true }
})
