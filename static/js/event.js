import { createEventScene } from './event-scene.js';

    const EVENT = JSON.parse(document.getElementById('event-data').textContent);
    const SEATS = JSON.parse(document.getElementById('seats-data').textContent);

    const ui = {
        hall: document.getElementById('hall'),
        overlay: document.getElementById('overlay'),
        tooltip: document.getElementById('tooltip'),
        toast: document.getElementById('toast'),
        ticketPanel: document.getElementById('ticket-panel'),
        panelClose: document.getElementById('panel-close'),
        panelExpand: document.getElementById('panel-expand'),
        exitSeat: document.getElementById('seat-exit'),
        bookingFields: document.getElementById('booking-fields'),
        row: document.getElementById('sel-row'),
        seat: document.getElementById('sel-seat'),
        note: document.getElementById('choice-note'),
        seatInput: document.getElementById('seat-id'),
        price: document.getElementById('ticket-price'),
        buy: document.getElementById('buy-button'),
        form: document.getElementById('booking-form'),
    };

    // Защита от двойной отправки формы
    ui.form.addEventListener('submit', (e) => {
        if (!ui.seatInput.value) { e.preventDefault(); return; }
        ui.buy.disabled = true;
        ui.buy.textContent = 'Бронируем…';
    });

    // Кнопка «Назад» не должна показывать устаревшие статусы мест
    window.addEventListener('pageshow', (e) => { if (e.persisted) window.location.reload(); });

    function showFatalError(message) {
        ui.overlay.hidden = false;
        ui.overlay.textContent = message;
    }

    let THREE;
    let OrbitControls;
    try {
        THREE = await import('three');
        ({ OrbitControls } = await import('three/addons/controls/OrbitControls.js'));
    } catch (error) {
        showFatalError('Не удалось загрузить библиотеку 3D-графики. Проверьте подключение к интернету и обновите страницу.');
        throw error;
    }

    /* ------------------------------------------------------------------ */
    /*  Сцена, камера, рендер                                              */
    /* ------------------------------------------------------------------ */
    const sceneState = createEventScene({ THREE, OrbitControls, EVENT, SEATS, ui, showFatalError });
    const {
        renderer, canvas, scene, camera, controls, SCREEN, point, seatObjects,
        hitMesh, stepMeshes, paintSeat, highlight, marker, EYE_HEIGHT,
    } = sceneState;

    const OVERVIEW_TARGET = point(0, 3.2, -5);
    const OVERVIEW_OFFSET = point(0, 4, 25.5);
    const STAGE_FOCUS = point(0, 3.5, SCREEN.z);

    function topView() {
        const target = point(0, 3.2, -4);
        const narrowScreenFactor = Math.max(
            Math.min(Math.max(1, 1.35 / camera.aspect), 1.35),
            EVENT.roomWidth / 26,
        );
        const position = point(0, 10.5, 28);
        position.sub(target).multiplyScalar(narrowScreenFactor).add(target);
        return { position, target, fov: 58 };
    }

    function overviewView() {
        // На узких экранах отодвигаем камеру, чтобы сцена помещалась целиком
        const factor = Math.max(
            Math.min(Math.max(1, 1.4 / camera.aspect), 2),
            EVENT.roomWidth / 26,
        );
        return {
            position: OVERVIEW_TARGET.clone().addScaledVector(OVERVIEW_OFFSET, factor),
            target: OVERVIEW_TARGET.clone(),
            fov: 44,
        };
    }

    function seatView(seat) {
        return {
            position: seat.position.clone().add(point(0, EYE_HEIGHT, 0)),
            target: STAGE_FOCUS.clone(),
            fov: 62,
        };
    }

    const PI = Math.PI;
    const LIMITS = {
        top: { zoom: true, pan: true, distance: [4, 48], polar: [0.12 * PI, 0.49 * PI], azimuth: Infinity, rotate: 0.9 },
        overview: { zoom: true, pan: false, distance: [8, 80], polar: [0.22 * PI, 0.485 * PI], azimuth: 0.18 * PI, rotate: 0.7 },
        // С места мы «поворачиваем голову», поэтому направление перетаскивания обратное
        seat: { zoom: false, pan: false, distance: [0.05, 0.15], polar: [0.28 * PI, 0.68 * PI], azimuth: Infinity, rotate: -0.35 },
    };
    const PAN_MIN = point(-10, -4, -6);
    const PAN_MAX = point(10, 10, 26);

    let currentMode = 'top';
    let selectedSeat = null;
    let flight = null;
    let userMoved = false;
    const droneKeys = new Set();

    function applyControlLimits(mode) {
        const limits = LIMITS[mode];
        controls.enableZoom = limits.zoom;
        controls.enablePan = limits.pan;
        controls.enableRotate = limits.rotate !== false;
        controls.zoomToCursor = mode === 'top'; // приближение туда, куда указывает мышь
        controls.zoomSpeed = 0.8;
        controls.panSpeed = 0.7;
        [controls.minDistance, controls.maxDistance] = limits.distance;
        [controls.minPolarAngle, controls.maxPolarAngle] = limits.polar;
        controls.minAzimuthAngle = -limits.azimuth;
        controls.maxAzimuthAngle = limits.azimuth;
        controls.rotateSpeed = limits.rotate;
    }

    function showMode(mode) {
        currentMode = mode;
        marker.visible = Boolean(selectedSeat) && mode !== 'seat';
    }

    function flyTo(mode, view) {
        // Гасим инерцию вращения, чтобы она не сработала после перелёта
        if (!flight) {
            controls.enableDamping = false;
            controls.update();
            controls.enableDamping = true;
        }

        // Начальная точка взгляда — прямо перед камерой, без рывка
        const forward = camera.getWorldDirection(point(0, 0, 0));
        const look = flight
            ? flight.look.clone()
            : camera.position.clone().addScaledVector(forward, camera.position.distanceTo(view.target));

        flight = { mode, look, ...view };
        userMoved = false;
        controls.enabled = false;
        camera.near = 0.05;
        hideHover();
        showMode(mode);
    }

    function finishFlight() {
        const { mode, position, target, fov } = flight;
        flight = null;
        camera.position.copy(position);
        camera.fov = fov;
        camera.near = mode === 'seat' ? 0.05 : 0.5;
        camera.updateProjectionMatrix();

        if (mode === 'seat') {
            // Центр вращения — чуть впереди глаз: камера остаётся в кресле
            const direction = target.clone().sub(position).normalize();
            controls.target.copy(position).addScaledVector(direction, 0.1);
        } else {
            controls.target.copy(target);
        }
        applyControlLimits(mode);
        controls.enabled = true;
        controls.update();
    }

    function updateFlight(delta) {
        const t = 1 - Math.exp(-delta * 3.6); // скорость не зависит от частоты кадров
        camera.position.lerp(flight.position, t);
        flight.look.lerp(flight.target, t);
        camera.fov = THREE.MathUtils.lerp(camera.fov, flight.fov, t);
        camera.updateProjectionMatrix();
        camera.lookAt(flight.look);

        if (camera.position.distanceTo(flight.position) < 0.02 && flight.look.distanceTo(flight.target) < 0.02) {
            finishFlight();
        }
    }

    // Ограничиваем перемещение свободной камеры границами зала
    function keepInsideHall() {
        const clamped = controls.target.clone().clamp(PAN_MIN, PAN_MAX);
        if (!clamped.equals(controls.target)) {
            const shift = clamped.sub(controls.target);
            controls.target.add(shift);
            camera.position.add(shift);
        }
    }

    function updateDrone(delta) {
        if (currentMode !== 'top' || droneKeys.size === 0) return;

        const forward = camera.getWorldDirection(point(0, 0, 0));
        forward.y = 0;
        forward.normalize();
        const right = forward.clone().cross(camera.up).normalize();
        const movement = point(0, 0, 0);
        const speed = 8 * delta;

        if (droneKeys.has('w')) movement.addScaledVector(forward, speed);
        if (droneKeys.has('s')) movement.addScaledVector(forward, -speed);
        if (droneKeys.has('d')) movement.addScaledVector(right, speed);
        if (droneKeys.has('a')) movement.addScaledVector(right, -speed);
        if (droneKeys.has('e')) movement.y += speed;
        if (droneKeys.has('q')) movement.y -= speed;

        camera.position.add(movement);
        controls.target.add(movement);
        userMoved = true;
    }

    window.addEventListener('keydown', (event) => {
        if (event.altKey || event.ctrlKey || event.metaKey ||
            event.target instanceof HTMLInputElement ||
            event.target instanceof HTMLTextAreaElement) return;
        const key = event.key.toLowerCase();
        if (!['w', 'a', 's', 'd', 'q', 'e'].includes(key)) return;
        event.preventDefault();
        droneKeys.add(key);
    });
    window.addEventListener('keyup', (event) => {
        droneKeys.delete(event.key.toLowerCase());
    });
    window.addEventListener('blur', () => droneKeys.clear());

    /* ------------------------------------------------------------------ */
    /*  Выбор места: Raycaster                                             */
    /* ------------------------------------------------------------------ */
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    let hoveredSeat = null;
    let toastTimer = null;

    function pickSeat(event) {
        const rect = canvas.getBoundingClientRect();
        pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
        pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
        raycaster.setFromCamera(pointer, camera);
        // Ступени участвуют в проверке, чтобы сквозь них нельзя было выбрать кресло
        const hit = raycaster.intersectObjects([hitMesh, ...stepMeshes], false)[0];
        return hit && hit.object === hitMesh ? seatObjects[hit.instanceId] : null;
    }

    function showToast(message) {
        ui.toast.textContent = message;
        ui.toast.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { ui.toast.hidden = true; }, 2200);
    }

    function selectSeat(seat) {
        if (seat.data.is_booked === 1) {
            showToast(`Ряд ${seat.data.row_num}, место ${seat.data.seat_num} уже занято`);
            return;
        }
        if (selectedSeat) {
            selectedSeat.selected = false;
            paintSeat(selectedSeat);
        }
        selectedSeat = seat;
        seat.selected = true;
        paintSeat(seat);

        highlight.position.copy(seat.position);
        highlight.rotation.y = seat.angle;
        highlight.visible = true;
        marker.position.copy(seat.position).add(point(0, 1.45, 0));

        ui.toast.hidden = true;
        ui.row.textContent = seat.data.row_num;
        ui.seat.textContent = seat.data.seat_num;
        ui.price.textContent = `${seat.data.price} сомони`;
        ui.note.textContent = 'Заполните поля для билета.';
        ui.seatInput.value = seat.data.id;
        ui.buy.disabled = false;
        ui.exitSeat.hidden = false;
        setTicketExpanded(Boolean(document.querySelector('.error')));
        ui.ticketPanel.classList.add('is-open');
        flyTo('seat', seatView(seat));
    }

    function setTicketExpanded(expanded) {
        ui.ticketPanel.classList.toggle('is-expanded', expanded);
        ui.bookingFields.hidden = !expanded;
        ui.panelExpand.setAttribute('aria-expanded', String(expanded));
        ui.panelExpand.textContent = expanded ? 'Свернуть' : 'Развернуть';
    }

    function exitSeat() {
        if (selectedSeat) {
            selectedSeat.selected = false;
            paintSeat(selectedSeat);
            selectedSeat = null;
        }

        highlight.visible = false;
        marker.visible = false;
        ui.row.textContent = '—';
        ui.seat.textContent = '—';
        ui.price.textContent = `от ${EVENT.basePrice} сомони`;
        ui.seatInput.value = '';
        ui.buy.disabled = true;
        ui.exitSeat.hidden = true;
        ui.note.textContent = SEATS.some((seat) => seat.is_booked === 0)
            ? 'Нажмите на свободное кресло в зале.'
            : 'Все места на это мероприятие заняты.';
        ui.ticketPanel.classList.remove('is-open');
        setTicketExpanded(false);
        hideHover();
        flyTo('top', topView());
    }

    function setHovered(seat) {
        if (hoveredSeat === seat) return;
        const previous = hoveredSeat;
        hoveredSeat = seat;
        if (previous) { previous.hovered = false; paintSeat(previous); }
        if (seat) { seat.hovered = true; paintSeat(seat); }
    }

    function hideHover() {
        setHovered(null);
        ui.tooltip.hidden = true;
        canvas.style.cursor = 'grab';
    }

    // Клик отличаем от вращения сцены по смещению указателя
    let pressed = null;

    canvas.addEventListener('pointerdown', (event) => {
        if (!event.isPrimary) { pressed = null; return; } // жест двумя пальцами
        if (event.button !== 0) return;
        pressed = { x: event.clientX, y: event.clientY };
        ui.tooltip.hidden = true;
    });

    canvas.addEventListener('pointerup', (event) => {
        if (!pressed || !event.isPrimary) return;
        const moved = Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y);
        pressed = null;
        if (moved > (event.pointerType === 'touch' ? 12 : 6)) return;
        const seat = pickSeat(event);
        // Откладываем, чтобы OrbitControls сначала завершил обработку события
        if (seat) setTimeout(() => selectSeat(seat), 0);
    });

    canvas.addEventListener('pointercancel', () => { pressed = null; });
    canvas.addEventListener('pointerleave', hideHover);

    canvas.addEventListener('pointermove', (event) => {
        if (event.pointerType === 'touch' || pressed) return;
        const seat = pickSeat(event);
        if (!seat) { hideHover(); return; }

        setHovered(seat);
        const booked = seat.data.is_booked === 1;
        const rect = ui.hall.getBoundingClientRect();
        ui.tooltip.textContent = `Ряд ${seat.data.row_num} · Место ${seat.data.seat_num} — ${booked ? 'занято' : `${seat.data.price} сомони`}`;
        ui.tooltip.style.left = `${event.clientX - rect.left}px`;
        ui.tooltip.style.top = `${event.clientY - rect.top}px`;
        ui.tooltip.hidden = false;
        canvas.style.cursor = booked ? 'not-allowed' : 'pointer';
    });

    ui.panelClose.addEventListener('click', () => {
        exitSeat();
    });
    ui.exitSeat.addEventListener('click', exitSeat);
    ui.panelExpand.addEventListener('click', () => {
        setTicketExpanded(!ui.ticketPanel.classList.contains('is-expanded'));
    });
    controls.addEventListener('start', () => { userMoved = true; });

    /* ------------------------------------------------------------------ */
    /*  Запуск                                                             */
    /* ------------------------------------------------------------------ */
    function placeTopView() {
        const view = topView();
        camera.position.copy(view.position);
        camera.fov = view.fov;
        camera.updateProjectionMatrix();
        controls.target.copy(view.target);
        controls.update();
    }

    function resize() {
        const width = ui.hall.clientWidth;
        const height = ui.hall.clientHeight;
        if (!width || !height) return;
        renderer.setSize(width, height, false);
        camera.aspect = width / height;
        camera.updateProjectionMatrix();
        if (currentMode === 'top' && !flight && !userMoved) placeTopView();
    }

    // Страница открывается с видом сверху: видны все кресла и сцена
    applyControlLimits('top');
    showMode('top');
    resize();
    new ResizeObserver(resize).observe(ui.hall);

    canvas.style.cursor = 'grab';
    ui.overlay.hidden = true;

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    // После ошибки в форме возвращаем ранее выбранное место
    const previousChoice = seatObjects.find((s) => s.data.id === EVENT.selectedSeatId);
    if (previousChoice && previousChoice.data.is_booked === 0) selectSeat(previousChoice);

    const clock = new THREE.Clock();
    let time = 0;

    renderer.setAnimationLoop(() => {
        const delta = Math.min(clock.getDelta(), 0.1);
        time += delta;

        if (flight) {
            updateFlight(delta);
        } else {
            controls.update();
            if (currentMode === 'top') {
                updateDrone(delta);
                keepInsideHall();
            }
        }

        if (!reducedMotion) marker.scale.setScalar(1 + Math.sin(time * 4) * 0.12);
        renderer.render(scene, camera);
    });
