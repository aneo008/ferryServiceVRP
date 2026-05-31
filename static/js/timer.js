/// Live clock: reload the simulated time every 2 seconds
$(document).ready(function () {
    intervalID = setInterval(function () {
        $("#printtimenow").load(location.href + " #printtimenow");
    }, 2000);
});

// Stop the clock polling (used when navigating away via a form submit)
function stop() {
    clearInterval(intervalID);
}

// Attach the stop handler to actions that trigger a full-page reload, but only
// to elements that actually exist on the current page (avoid null/undefined errors).
$(document).ready(function () {
    var restart = document.getElementById("restart");
    if (restart) {
        restart.addEventListener("click", stop);
    }
    document.querySelectorAll("#delete, #submit, #skiptime").forEach(function (el) {
        el.addEventListener("click", stop);
    });
});
