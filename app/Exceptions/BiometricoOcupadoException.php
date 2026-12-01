<?php

namespace App\Exceptions;

class BiometricoOcupadoException extends \RuntimeException
{
    public function __construct()
    {
        parent::__construct('El biometrico esta ocupado por otro proceso de este sistema. Intenta nuevamente en unos segundos.');
    }
}
