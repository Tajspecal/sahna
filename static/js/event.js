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
        viewButtons: [...document.querySelectorAll('[data-camera-view]')],
        fullscreen: document.getElementById('fullscreen-toggle'),
        zoomIn: document.getElementById('zoom-in'),
        zoomOut: document.getElementById('zoom-out'),
        resetView: document.getElementById('reset-view'),
        exitSeat: document.getElementById('seat-exit'),
        bookingFields: document.getElementById('booking-fields'),
        selectedSeats: document.getElementById('selected-seats'),
        note: document.getElementById('choice-note'),
        seatIds: document.getElementById('seat-ids'),
        price: document.getElementById('ticket-price'),
        buy: document.getElementById('buy-button'),
        form: document.getElementById('booking-form'),
        email: document.getElementById('buyer-email'),
        phone: document.getElementById('buyer-phone'),
        name: document.getElementById('buyer-name'),
        paymentModal: document.getElementById('payment-modal'),
        paymentClose: document.getElementById('payment-close'),
        paymentFill: document.getElementById('payment-fill'),
        paymentPay: document.getElementById('payment-pay'),
        paymentEvent: document.getElementById('payment-event'),
        paymentStatus: document.getElementById('payment-status'),
        paidTickets: document.getElementById('paid-tickets'),
        cardNumber: document.getElementById('test-card-number'),
        cardExpiry: document.getElementById('test-card-expiry'),
        cardCvv: document.getElementById('test-card-cvv'),
    };

    const selectedSeats = new Map();
    let reservationUuid = null;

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

    const STAGE_FOCUS = point(0, 3.5, SCREEN.z);

    function hallView() {
        const target = point(0, 7, 8);
        const fitFactor = Math.max(
            Math.min(Math.max(1, 1.5 / camera.aspect), 1.4),
            EVENT.roomWidth / 36,
        );
        const position = point(0, 42, 38);
        position.sub(target).multiplyScalar(fitFactor).add(target);
        return { position, target, fov: 44 };
    }

    function overviewView() {
        const target = point(0, 7, 8);
        const fitFactor = Math.max(
            Math.min(Math.max(1, 1.4 / camera.aspect), 1.8),
            EVENT.roomWidth / 36,
        );
        const position = point(0, 47, 43);
        position.sub(target).multiplyScalar(fitFactor).add(target);
        return { position, target, fov: 48 };
    }

    function topView() {
        const target = point(0, 0, 9);
        const distance = Math.max(38, EVENT.roomWidth * 1.15);
        return {
            position: point(0, distance, 9),
            target,
            fov: 44,
        };
    }

    function planView() {
        const target = point(0, 0, 9);
        const distance = Math.max(45, EVENT.roomWidth * 1.3);
        return { position: point(0, distance, 9), target, fov: 38 };
    }

    function sideView() {
        const target = point(0, 3.2, -3);
        const sideDistance = EVENT.roomWidth / 2 + 14;
        return {
            position: point(sideDistance, 14, 4),
            target,
            fov: 48,
        };
    }

    function stageView() {
        return {
            position: point(0, 8, -2),
            target: point(0, 3.5, 14),
            fov: 52,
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
        hall: { zoom: true, pan: false, distance: [8, 80], polar: [0.12 * PI, 0.49 * PI], azimuth: 0.45 * PI, rotate: 0.7 },
        overview: { zoom: true, pan: false, distance: [8, 90], polar: [0.12 * PI, 0.49 * PI], azimuth: Infinity, rotate: 0.8 },
        top: { zoom: true, pan: false, distance: [12, 80], polar: [0.12 * PI, 0.49 * PI], azimuth: Infinity, rotate: 0.8 },
        plan: { zoom: true, pan: true, distance: [24, 80], polar: [0.005 * PI, 0.08 * PI], azimuth: 0.04 * PI, rotate: false },
        side: { zoom: true, pan: false, distance: [8, 80], polar: [0.12 * PI, 0.49 * PI], azimuth: Infinity, rotate: 0.8 },
        stage: { zoom: true, pan: false, distance: [8, 70], polar: [0.12 * PI, 0.49 * PI], azimuth: Infinity, rotate: 0.8 },
        // С места мы «поворачиваем голову», поэтому направление перетаскивания обратное
        seat: { zoom: false, pan: false, distance: [0.05, 0.15], polar: [0.28 * PI, 0.68 * PI], azimuth: Infinity, rotate: -0.35 },
    };
    const PAN_MIN = point(-EVENT.roomWidth / 2, -4, -8);
    const PAN_MAX = point(EVENT.roomWidth / 2, 20, 32);

    let currentMode = 'hall';
    let selectedSeat = null;
    let flight = null;
    let userMoved = false;
    const droneKeys = new Set();

    function applyControlLimits(mode) {
        const limits = LIMITS[mode];
        controls.enableZoom = limits.zoom;
        controls.enablePan = limits.pan;
        controls.enableRotate = limits.rotate !== false;
        controls.zoomToCursor = mode === 'hall' || mode === 'overview' || mode === 'top';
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
        ui.viewButtons.forEach((button) => {
            button.classList.toggle('is-active', button.dataset.cameraView === mode);
            button.setAttribute('aria-pressed', String(button.dataset.cameraView === mode));
        });
        ui.zoomIn.disabled = !LIMITS[mode].zoom;
        ui.zoomOut.disabled = !LIMITS[mode].zoom;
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

    const CAMERA_VIEWS = {
        hall: hallView,
        overview: overviewView,
        top: topView,
        plan: planView,
        side: sideView,
        stage: stageView,
    };
    ui.viewButtons.forEach((button) => {
        button.addEventListener('click', () => {
            const mode = button.dataset.cameraView;
            flyTo(mode, CAMERA_VIEWS[mode]());
        });
    });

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
        if (!['hall', 'overview', 'top'].includes(currentMode) || droneKeys.size === 0) return;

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

    function zoomBy(factor) {
        if (flight || !LIMITS[currentMode].zoom) return;
        const distance = camera.position.distanceTo(controls.target);
        const nextDistance = THREE.MathUtils.clamp(
            distance * factor,
            controls.minDistance,
            controls.maxDistance,
        );
        const direction = camera.position.clone().sub(controls.target).normalize();
        camera.position.copy(controls.target).addScaledVector(direction, nextDistance);
        controls.update();
        userMoved = true;
    }

    ui.zoomIn.addEventListener('click', () => zoomBy(0.82));
    ui.zoomOut.addEventListener('click', () => zoomBy(1.22));
    ui.resetView.addEventListener('click', () => {
        if (flight) return;
        if (selectedSeat) flyTo('seat', seatView(selectedSeat));
        else flyTo('hall', hallView());
    });
    ui.fullscreen.addEventListener('click', () => {
        if (!document.fullscreenEnabled) {
            showToast('Полный экран недоступен в этом браузере.');
            return;
        }
        const fullscreenAction = document.fullscreenElement
            ? document.exitFullscreen()
            : ui.hall.requestFullscreen();
        fullscreenAction.catch((error) => {
            console.error('Не удалось изменить режим полного экрана.', error);
            showToast('Не удалось изменить режим полного экрана.');
        });
    });
    document.addEventListener('fullscreenchange', () => {
        const label = document.fullscreenElement ? 'Выйти из полного экрана' : 'Полный экран';
        ui.fullscreen.setAttribute('aria-label', label);
        ui.fullscreen.title = label;
    });

    function renderSelectedSeats() {
        ui.selectedSeats.replaceChildren();
        let total = 0;
        selectedSeats.forEach((seat) => {
            total += seat.data.price;
            const row = document.createElement('div');
            row.className = 'selected-seat-row';
            row.innerHTML = `
                <span>Ряд <strong>${seat.data.row_num}</strong></span>
                <span>Место <strong>${seat.data.seat_num}</strong></span>
                <span><strong>${seat.data.price}</strong> сомони</span>
            `;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'remove-seat';
            remove.textContent = '×';
            remove.setAttribute('aria-label', `Убрать ряд ${seat.data.row_num}, место ${seat.data.seat_num}`);
            remove.addEventListener('click', () => removeSelectedSeat(seat));
            row.append(remove);
            ui.selectedSeats.append(row);
        });

        ui.seatIds.value = [...selectedSeats.keys()].join(',');
        ui.price.textContent = `${total} сомони`;
        ui.buy.disabled = selectedSeats.size === 0;
        ui.exitSeat.hidden = selectedSeats.size === 0;
        ui.note.textContent = selectedSeats.size
            ? 'Заполните данные покупателя.'
            : (SEATS.some((seat) => seat.is_booked === 0)
                ? 'Нажмите на свободное кресло в зале.'
                : 'Все места на это мероприятие заняты.');
        ui.bookingFields.hidden = selectedSeats.size === 0;
        ui.ticketPanel.classList.toggle('is-open', selectedSeats.size > 0);
    }

    function removeSelectedSeat(seat) {
        if (!selectedSeats.has(seat.data.id)) return;
        selectedSeats.delete(seat.data.id);
        seat.selected = false;
        paintSeat(seat);
        if (selectedSeat === seat) {
            selectedSeat = [...selectedSeats.values()].at(-1) || null;
        }
        if (selectedSeat) {
            highlight.position.copy(selectedSeat.position);
            highlight.rotation.y = selectedSeat.angle;
            highlight.visible = true;
            marker.position.copy(selectedSeat.position).add(point(0, 1.45, 0));
            flyTo('seat', seatView(selectedSeat));
        } else {
            highlight.visible = false;
            marker.visible = false;
            flyTo('hall', hallView());
        }
        renderSelectedSeats();
    }

    function selectSeat(seat) {
        if (seat.data.is_booked === 1) {
            showToast(`Ряд ${seat.data.row_num}, место ${seat.data.seat_num} уже занято`);
            return;
        }
        if (selectedSeats.has(seat.data.id)) {
            removeSelectedSeat(seat);
            return;
        }

        selectedSeat = seat;
        seat.selected = true;
        selectedSeats.set(seat.data.id, seat);
        paintSeat(seat);

        highlight.position.copy(seat.position);
        highlight.rotation.y = seat.angle;
        highlight.visible = true;
        marker.position.copy(seat.position).add(point(0, 1.45, 0));
        ui.toast.hidden = true;
        renderSelectedSeats();
        setTicketExpanded(false);
        ui.ticketPanel.classList.add('is-open');
        flyTo('seat', seatView(seat));
    }

    function setTicketExpanded(expanded) {
        ui.ticketPanel.classList.toggle('is-expanded', expanded);
        ui.bookingFields.hidden = !expanded;
        ui.panelExpand.setAttribute('aria-expanded', String(expanded));
        ui.panelExpand.textContent = expanded ? 'Свернуть' : 'Развернуть';
    }

    async function readApiResponse(response) {
        const contentType = response.headers.get('content-type') || '';
        if (!contentType.includes('application/json')) {
            if (response.status === 404) {
                throw new Error('Сервер не распознал запрос. Перезапустите приложение и обновите страницу.');
            }
            throw new Error(`Сервер вернул неожиданный ответ (HTTP ${response.status}).`);
        }
        return response.json();
    }

    function exitSeat() {
        selectedSeats.forEach((seat) => {
            seat.selected = false;
            paintSeat(seat);
        });
        selectedSeats.clear();
        selectedSeat = null;
        highlight.visible = false;
        marker.visible = false;
        reservationUuid = null;
        renderSelectedSeats();
        ui.ticketPanel.classList.remove('is-open');
        setTicketExpanded(false);
        hideHover();
        flyTo('hall', hallView());
    }

    ui.form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!selectedSeats.size) return;
        const seatIds = [...selectedSeats.keys()];
        ui.buy.disabled = true;
        ui.buy.textContent = 'Резервируем…';
        ui.paymentStatus.textContent = '';

        try {
            const response = await fetch(`${window.location.pathname}/reserve`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: ui.name.value,
                    phone: ui.phone.value,
                    email: ui.email.value,
                    seat_ids: seatIds,
                }),
            });
            const result = await readApiResponse(response);
            if (!response.ok) throw new Error(result.error || 'Не удалось зарезервировать места.');
            reservationUuid = result.reservation_uuid;
            ui.paymentEvent.textContent =
                `${result.event_title} · Итого: ${result.total} сомони`;
            ui.paymentPay.textContent = `Оплатить ${result.total} сомони`;
            ui.paymentStatus.textContent = '';
            ui.paidTickets.replaceChildren();
            ui.paymentModal.hidden = false;
        } catch (error) {
            showToast(error.message);
        } finally {
            ui.buy.disabled = selectedSeats.size === 0;
            ui.buy.textContent = 'Купить билет(ы)';
        }
    });

    ui.paymentFill.addEventListener('click', () => {
        ui.cardNumber.value = '8600 0000 0000 0000';
        ui.cardExpiry.value = '12/30';
        ui.cardCvv.value = '123';
    });

    ui.paymentClose.addEventListener('click', () => {
        ui.paymentModal.hidden = true;
    });

    ui.paymentPay.addEventListener('click', async () => {
        if (!reservationUuid) return;
        ui.paymentPay.disabled = true;
        ui.paymentPay.textContent = 'Проверяем оплату…';
        ui.paymentStatus.textContent = '';
        try {
            const response = await fetch(`${window.location.pathname}/pay`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ reservation_uuid: reservationUuid }),
            });
            const result = await readApiResponse(response);
            if (!response.ok) throw new Error(result.error || 'Оплата не выполнена.');

            ui.paymentEvent.textContent =
                `${result.event_title} · ${result.event_date}`;
            ui.paidTickets.replaceChildren();
            result.tickets.forEach((ticket) => {
                const card = document.createElement('div');
                card.className = 'paid-ticket';
                card.innerHTML = `
                    <div>
                        <strong>${result.event_title}</strong><br>
                        Ряд ${ticket.row_num} · Место ${ticket.seat_num}<br>
                        ${ticket.price} сомони<br>
                        Код: ${ticket.ticket_code}
                    </div>
                    <img src="${ticket.qr_url}" alt="QR-код билета">
                `;
                ui.paidTickets.append(card);
            });
            ui.paymentStatus.textContent =
                `Оплата успешна. Общая сумма: ${result.total} сомони.`;
            ui.paymentStatus.style.color = '#34d399';
            if (result.email_error) {
                console.error(`Ошибка отправки билетов на Email: ${result.email_error}`);
                ui.paymentStatus.textContent += ` Email не отправлен: ${result.email_error}`;
            }
            selectedSeats.forEach((seat) => {
                seat.data.is_booked = 1;
                seat.selected = false;
                paintSeat(seat);
            });
            selectedSeats.clear();
            selectedSeat = null;
            reservationUuid = null;
            highlight.visible = false;
            marker.visible = false;
            renderSelectedSeats();
        } catch (error) {
            ui.paymentStatus.style.color = '#fca5a5';
            ui.paymentStatus.textContent = error.message;
        } finally {
            ui.paymentPay.disabled = false;
            ui.paymentPay.textContent = 'Оплатить';
        }
    });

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
    function placeHallView() {
        const view = hallView();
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
        if (currentMode === 'hall' && !flight && !userMoved) placeHallView();
    }

    // Начинаем с приподнятого вида из зала, как на схеме зрительного зала.
    applyControlLimits('hall');
    showMode('hall');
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
            if (['hall', 'overview', 'top'].includes(currentMode)) {
                updateDrone(delta);
                keepInsideHall();
            }
        }

        if (!reducedMotion) marker.scale.setScalar(1 + Math.sin(time * 4) * 0.12);
        renderer.render(scene, camera);
    });
