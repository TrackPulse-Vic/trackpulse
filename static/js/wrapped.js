const scroller = document.querySelector('.wrapped-cards');
const cards = [...scroller.querySelectorAll('.card')];
const stops = document.querySelector('.wrapped-stops');
const back = document.getElementById('back');
const next = document.getElementById('next');

// ---- moving between cards
let moving = 0;
let target = 0;
function goTo(card) {
    target = cards.indexOf(card);
    cancelAnimationFrame(moving);
    const from = scroller.scrollLeft;
    const to = Math.min(card.offsetLeft, scroller.scrollWidth - scroller.clientWidth);
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
        scroller.scrollLeft = to;
        return;
    }
    scroller.style.scrollSnapType = 'none'; // snapping fights with the animation
    const start = performance.now();
    const step = (now) => {
        const part = Math.min(1, Math.max(0, now - start) / 350);
        scroller.scrollLeft = from + (to - from) * (1 - (1 - part) ** 3);
        if (part < 1) moving = requestAnimationFrame(step);
        else {
            moving = 0;
            scroller.style.scrollSnapType = '';
        }
    };
    moving = requestAnimationFrame(step);
}
cards.forEach((card) => {
    const stop = document.createElement('button');
    stop.type = 'button';
    stop.textContent = card.dataset.stop;
    stop.addEventListener('click', () => goTo(card));
    stops.append(stop);
});

let current = 0;
function update() {
    const { scrollLeft, clientWidth, scrollWidth } = scroller;
    const atEnd = scrollLeft + clientWidth >= scrollWidth - 4;
    const seen = cards.map((card) => card.offsetLeft)
        .map((left, i) => left < scrollLeft + clientWidth - cards[i].offsetWidth / 2);
    current = cards.findIndex((card) => card.offsetLeft + card.offsetWidth / 2 > scrollLeft);
    [...stops.children].forEach((stop, i) => {
        stop.classList.toggle('passed', seen[i]);
        stop.toggleAttribute('aria-current', i === current);
    });
    back.disabled = scrollLeft < 4;
    next.disabled = atEnd;
}
back.addEventListener('click', () => goTo(cards[Math.max(0, current - 1)]));
next.addEventListener('click', () => goTo(cards[Math.min(cards.length - 1, current + 1)]));
scroller.addEventListener('scroll', update, { passive: true });
window.addEventListener('resize', () => {
    if (matchMedia('(pointer: coarse)').matches && !moving) scroller.scrollLeft = cards[target].offsetLeft;
    update();
});
update();

// one card per swipe, browsers can skip a few on a fast one
let drag = null;
scroller.addEventListener('pointerdown', (event) => {
    if (event.pointerType !== 'touch' || !event.isPrimary || !matchMedia('(pointer: coarse)').matches) return;
    drag = { x: event.clientX, left: scroller.scrollLeft, card: moving ? target : current, time: event.timeStamp, moved: false };
    cancelAnimationFrame(moving);
    moving = 0;
});
scroller.addEventListener('pointermove', (event) => {
    if (!drag || !event.isPrimary) return;
    const distance = event.clientX - drag.x;
    if (!drag.moved && Math.abs(distance) < 8) return;
    if (!drag.moved) scroller.setPointerCapture(event.pointerId);
    drag.moved = true;
    scroller.scrollLeft = drag.left - distance;
});
function letGo(event) {
    if (!drag || !event.isPrimary) return;
    const { x, card, time } = drag;
    drag = null;
    const distance = event.type === 'pointerup' ? event.clientX - x : 0;
    const quick = Math.abs(distance) > 30 && Math.abs(distance) / (event.timeStamp - time) > 0.3;
    const move = quick || Math.abs(distance) > cards[card].offsetWidth / 4 ? -Math.sign(distance) : 0;
    goTo(cards[Math.min(cards.length - 1, Math.max(0, card + move))]);
}
scroller.addEventListener('pointerup', letGo);
scroller.addEventListener('pointercancel', letGo);

// ---- a photo of one of the trains they got the most
(async () => {
    const figure = document.querySelector('.card figure');
    if (!figure) return;
    for (const train of wrapped.trains) {
        const [photo] = await vehiclePhotos.find(train.mode, train.number, train.type).catch(() => []);
        if (!photo) continue;
        const link = document.createElement('a');
        link.href = `https://victorianrailphotos.com/photos/${photo.kind}/${photo.id}`;
        link.target = '_blank';
        link.rel = 'noopener';
        const image = new Image();
        image.alt = `${photo.type || ''} ${photo.carriage}`.trim();
        image.src = `https://victorianrailphotos.com/api/image/${photo.kind}/${photo.id}?tier=optimised`;
        image.addEventListener('error', () => { figure.hidden = true; });
        const credit = document.createElement('figcaption');
        credit.textContent = `${photo.carriage}, © ${photo.photographer || 'Unknown'}`;
        link.append(image);
        figure.append(link, credit);
        figure.hidden = false;
        return;
    }
})();

// ---- the picture to share
const canvas = document.querySelector('canvas');
function drawPicture() {
    const draw = canvas.getContext('2d');
    const font = (size, weight = 400) => { draw.font = `${weight} ${size}px "Noto Sans", Arial, sans-serif`; };
    draw.fillStyle = '#f6f5f0';
    draw.fillRect(0, 0, 1080, 1350);

    draw.fillStyle = '#111';
    font(150, 800);
    draw.fillText(wrapped.year, 56, 178);
    font(34);
    draw.textAlign = 'right';
    draw.fillText('TrackPulse', 1020, 96);
    draw.textAlign = 'left';

    if (wrapped.box) {
        const [left, top, width, height] = wrapped.box;
        const area = { x: 60, y: 220, width: 960, height: 660 };
        const scale = Math.min(area.width / width, area.height / height);
        draw.save();
        draw.beginPath();
        draw.rect(0, area.y, 1080, area.height);
        draw.clip();
        draw.translate(area.x + (area.width - width * scale) / 2, area.y + (area.height - height * scale) / 2);
        draw.scale(scale, scale);
        draw.translate(-left, -top);
        draw.lineCap = draw.lineJoin = 'round';
        document.querySelectorAll('#network path').forEach((path) => {
            draw.strokeStyle = path.getAttribute('stroke');
            draw.lineWidth = (path.classList.contains('ridden') ? 9 : 4) / scale;
            draw.stroke(new Path2D(path.getAttribute('d')));
        });
        draw.restore();
    }

    draw.fillStyle = '#111';
    draw.fillRect(0, 920, 1080, 430);
    draw.fillStyle = '#fff';
    wrapped.numbers.forEach(([number, label], i) => {
        const x = i % 2 ? 560 : 60;
        const y = 1020 + Math.floor(i / 2) * 125;
        font(84, 800);
        draw.fillText(number, x, y);
        const width = draw.measureText(number).width;
        font(36);
        draw.fillText(label, x + width + 16, y);
    });
    if (wrapped.topLine) {
        font(36);
        draw.fillText(`Top line: ${wrapped.topLine}`, 60, 1270, 960);
    }
}

document.fonts.ready.then(() => {
    drawPicture();
    canvas.toBlob((blob) => {
        const save = document.getElementById('save-picture');
        save.href = URL.createObjectURL(blob);
        const file = new File([blob], save.download, { type: 'image/png' });
        const share = document.getElementById('share-picture');
        if (!navigator.canShare?.({ files: [file] })) return;
        share.hidden = false;
        share.addEventListener('click', () => navigator.share({ files: [file] }).catch((error) => {
            if (error.name !== 'AbortError') alert("Couldn't share it. Save the picture instead.");
        }));
    });
});
