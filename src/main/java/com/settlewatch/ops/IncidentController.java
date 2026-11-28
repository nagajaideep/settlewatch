package com.settlewatch.ops;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

@RestController
@RequestMapping("/ops/incidents")
public class IncidentController {

    private final IncidentRepository incidents;

    public IncidentController(IncidentRepository incidents) {
        this.incidents = incidents;
    }

    @GetMapping
    public List<Incident> recent(@RequestParam(defaultValue = "50") int limit) {
        return incidents.recent(Math.min(Math.max(limit, 1), 200));
    }

    @GetMapping("/stats")
    public IncidentRepository.Stats stats() {
        return incidents.stats();
    }

    @GetMapping("/{key}")
    public ResponseEntity<Incident> one(@PathVariable String key) {
        return ResponseEntity.of(incidents.byKey(key));
    }
}
