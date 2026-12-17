// Independent, cancelable waits for the three parts of an operating study.
export async function fetchStudy(url, options) {
  for (let delay=320;;delay=Math.min(1700,delay*1.35)) {
    const result=await fetch(url,options);
    if(result.status!==202) return result;
    await result.text();
    await new Promise(resolve=>setTimeout(resolve,delay));
    options.signal?.throwIfAborted();
  }
}
