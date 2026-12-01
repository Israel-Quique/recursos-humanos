<?php

namespace Tests\Feature;

use App\Exceptions\BiometricoOcupadoException;
use App\Models\BiometricoDispositivo;
use App\Services\ConexionBiometricoService;
use App\Services\ExtraccionBiometricoZkService;
use App\Services\SincronizacionBiometricoService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Cache;
use Tests\TestCase;

class BiometricoConcurrenciaTest extends TestCase
{
    use RefreshDatabase;

    public function test_pausa_automatica_conserva_el_error_y_no_reserva_el_reloj(): void
    {
        $stored = BiometricoDispositivo::query()->create([
            'ip' => '192.0.2.1', 'port' => 4370, 'department' => 'Pando',
            'branch' => 'Pando', 'is_active' => true,
            'last_seen_at' => now()->subMinute(), 'last_error' => 'Fallo anterior de sesion',
        ]);
        $before = $stored->last_seen_at->toDateTimeString();
        $device = $stored->toArray();
        $lockKey = ConexionBiometricoService::claveBloqueoSesion($device);
        Cache::put($lockKey.':reintento:4370', ['failures' => 1, 'until' => now()->addMinutes(2)->timestamp], 3600);

        $result = app(SincronizacionBiometricoService::class)->sincronizarDispositivo($device, revisarHoraProgramada: true);

        $this->assertSame('aplazado', $result['status']);
        $this->assertSame($before, $stored->fresh()->last_seen_at->toDateTimeString());
        $this->assertSame('Fallo anterior de sesion', $stored->fresh()->last_error);
        $lock = Cache::lock($lockKey, 60);
        $this->assertTrue($lock->get());
        $lock->release();
    }

    public function test_sondeo_ocupado_no_abre_socket_ni_sobrescribe_el_estado_guardado(): void
    {
        $server = stream_socket_server('tcp://127.0.0.1:0');
        $this->assertIsResource($server);
        $port = (int) substr(strrchr(stream_socket_get_name($server, false), ':'), 1);
        $stored = BiometricoDispositivo::query()->create([
            'ip' => '127.0.0.1', 'port' => $port, 'department' => 'Cochabamba',
            'branch' => 'Cochabamba', 'is_active' => true,
            'last_seen_at' => now()->subMinute(), 'last_error' => null,
        ]);
        $before = $stored->last_seen_at->toDateTimeString();
        $lock = Cache::lock(ConexionBiometricoService::claveBloqueoSesion($stored->toArray()), 60);
        $this->assertTrue($lock->get());
        try {
            $service = app(ConexionBiometricoService::class);
            $result = $service->probarConexion(0);
            $this->assertTrue($result['busy']);
            $this->assertStringStartsWith('Ocupado |', $service->estadoDispositivos()[0]['last_sync']);
            $this->assertFalse(@stream_socket_accept($server, 0));
            $this->assertSame($before, $stored->fresh()->last_seen_at->toDateTimeString());
            $this->assertNull($stored->fresh()->last_error);
        } finally {
            $lock->release();
            fclose($server);
        }
    }

    public function test_todas_las_operaciones_zk_respetan_el_mismo_bloqueo(): void
    {
        $device = ['ip' => '192.0.2.1', 'port' => 4370];
        $lock = Cache::lock(ConexionBiometricoService::claveBloqueoSesion($device), 60);
        $this->assertTrue($lock->get());
        try {
            $service = app(ExtraccionBiometricoZkService::class);
            foreach (['extraerMarcaciones', 'probarSesion', 'sincronizarReloj'] as $method) {
                try {
                    $service->$method($device);
                    $this->fail("La operacion {$method} ignoro el bloqueo.");
                } catch (BiometricoOcupadoException $exception) {
                    $this->assertStringContainsString('ocupado', $exception->getMessage());
                }
            }
        } finally {
            $lock->release();
        }
    }

    public function test_sincronizacion_ocupada_conserva_el_ultimo_estado_del_reloj(): void
    {
        $stored = BiometricoDispositivo::query()->create([
            'ip' => '192.0.2.1', 'port' => 4370, 'department' => 'Tarija',
            'branch' => 'Tarija', 'is_active' => true,
            'last_seen_at' => now()->subMinute(), 'last_error' => 'Error anterior',
        ]);
        $before = $stored->last_seen_at->toDateTimeString();
        $lock = Cache::lock(ConexionBiometricoService::claveBloqueoSesion($stored->toArray()), 60);
        $this->assertTrue($lock->get());
        try {
            $result = app(SincronizacionBiometricoService::class)->sincronizarDispositivo($stored->toArray());
            $this->assertSame('ocupado', $result['status']);
            $this->assertSame($before, $stored->fresh()->last_seen_at->toDateTimeString());
            $this->assertSame('Error anterior', $stored->fresh()->last_error);
        } finally {
            $lock->release();
        }
    }
}
